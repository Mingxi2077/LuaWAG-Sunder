#include "audio/audio.hpp"

#include <algorithm>
#include <array>
#include <cstdio>
#include <iterator>
#include <semaphore>
#include <string_view>
#include <tuple>
#include <thread>
#include <type_traits>
#include <vector>

namespace {

using mixer = wag::audio::system;
constexpr int wav_frames = 4096;
constexpr int wav_channels = 2;
constexpr std::int16_t amplitude_a = 8192;
constexpr std::int16_t amplitude_b = 16384;
constexpr std::size_t queue_capacity = mixer::kMaxPending - 1;

struct mixer_probe { friend auto fields(mixer_probe); };
struct send_probe { friend auto fields(send_probe); };
struct recv_probe { friend auto fields(recv_probe); };

// Bind to the actual mixer type in this test TU, without changing the engine's class definition.
template <class Probe, auto... Members>
struct access {
    friend auto fields(Probe) { return std::tuple{Members...}; }
};

template struct access<mixer_probe, &mixer::muted_, &mixer::render_, &mixer::pcm_slots_,
                       &mixer::retired_, &mixer::pcm_free_, &mixer::pending_,
                       &mixer::send_, &mixer::recv_, &mixer::voices_>;
const auto [muted, render, slots, retired, free_slots, pending, send, recv, voices] = fields(mixer_probe{});

using send_queue = std::remove_reference_t<decltype(mixer{}.*send)>;
using recv_queue = std::remove_reference_t<decltype(mixer{}.*recv)>;
template struct access<send_probe, &send_queue::buf_, &send_queue::head_, &send_queue::tail_>;
template struct access<recv_probe, &recv_queue::buf_, &recv_queue::head_, &recv_queue::tail_>;

struct queue_state {
    std::size_t count = 0;
    bool has_target = false;
};

template <class Queue, class Probe>
queue_state inspect(const Queue& queue, Probe probe, std::uint32_t target) {
    const auto [buffer, head, tail] = fields(probe);
    const auto& entries = queue.*buffer;
    const auto end = (queue.*head).load();
    queue_state state;
    for (std::size_t i = (queue.*tail).load(); i != end; i = (i + 1) % std::size(entries)) {
        ++state.count;
        state.has_target |= entries[i].id == target;
    }
    return state;
}

std::uint32_t slot_of(std::uint64_t handle) {
    return static_cast<std::uint32_t>(handle & 0x1fffff);
}

const wag::audio::pcm* find_pcm(const mixer& audio, std::uintptr_t address) {
    for (const auto& pcm : audio.*slots) {
        if (reinterpret_cast<std::uintptr_t>(pcm.get()) == address) { return pcm.get(); }
    }
    for (const auto& pcm : audio.*retired) {
        if (reinterpret_cast<std::uintptr_t>(pcm.get()) == address) { return pcm.get(); }
    }
    return nullptr;
}

struct pcm_case {
    mixer audio;
    const char* scenario;
    std::uint64_t old;
    std::uint32_t old_slot;
    std::uintptr_t address;
    std::uintptr_t buffer;

    pcm_case(const char* label, const char* a)
        : scenario(label), old(audio.load("old", a)), old_slot(slot_of(old)),
          address(reinterpret_cast<std::uintptr_t>((audio.*slots).at(old_slot).get())),
          buffer(reinterpret_cast<std::uintptr_t>((audio.*slots).at(old_slot)->samples.data())) {
        // No device is opened: each case controls when render_ is allowed to run.
        (audio.*muted).store(false);
    }

    template <int frames = 1>
    std::int16_t mix() {
        std::int16_t out[frames * wav_channels]{};
        (audio.*render)(out, frames);
        return out[0];
    }

    std::int16_t step() {
        audio.commit();
        const auto sample = mix();
        audio.pump();
        return sample;
    }

    const wag::audio::pcm* original_pcm() const { return find_pcm(audio, address); }

    bool samples_intact() const {
        const auto* pcm = original_pcm();
        return pcm && pcm->samples.size() == wav_frames * wav_channels &&
               reinterpret_cast<std::uintptr_t>(pcm->samples.data()) == buffer &&
               pcm->samples.front() == amplitude_a;
    }

    int refs() const {
        const auto* pcm = original_pcm();
        return pcm ? pcm->refs.load() : 0;
    }

    bool still_held(int count) const { return refs() == count && samples_intact(); }

    bool detach() {
        audio.unload("old");
        std::uint64_t lookup = 0;
        return !audio.lookup("old", lookup) && audio.duration(old) < 0;
    }

    bool mixing(std::uint32_t target) const {
        std::uint32_t voice = 0;
        std::uint64_t handle = 0;
        return audio.current_music(voice, handle) && voice == target && handle == old;
    }

    bool on_free_list() const {
        const auto& free = audio.*free_slots;
        return std::find(free.begin(), free.end(), old_slot) != free.end();
    }

    bool observe_return(const char* name, const char* b) {
        const auto* pcm = original_pcm();
        const auto count = refs();
        const auto capacity = pcm ? pcm->samples.capacity() : 0;
        const bool candidate = on_free_list();
        const auto next = audio.load(name, b);
        const auto* retained = original_pcm();
        const auto* replacement = (audio.*slots).at(slot_of(next)).get();
        const bool reused = retained && retained == replacement && !retained->samples.empty() &&
                            retained->samples.front() == amplitude_b;
        const auto remaining = retained && !reused ? retained->samples.capacity() : 0;
        std::fprintf(stderr, "audio-pcm-reclaim %s: old=%u refs=%d capacity=%zu candidate=%d after=%u reused=%d retained=%zu load=%s\n",
                     scenario, old_slot, count, capacity, candidate, slot_of(next), reused, remaining, name);
        const auto replacement_address = reinterpret_cast<std::uintptr_t>(replacement);
        const auto refs_loaded = replacement->refs.load();
        const auto samples_b = replacement->samples;
        audio.pump();
        const auto* pumped = find_pcm(audio, replacement_address);
        const auto refs_pumped = pumped ? pumped->refs.load() : -1;
        std::uint64_t found = 0;
        const bool registered = audio.lookup(name, found) && found == next &&
                                audio.duration(next) == static_cast<double>(wav_frames) / 44100;
        const bool intact = pumped && pumped->frames == wav_frames &&
                            samples_b.size() == wav_frames * wav_channels && samples_b.front() == amplitude_b &&
                            pumped->samples == samples_b;
        std::int16_t sample_b = 0;
        bool played_b = false;
        if (registered && intact && refs_loaded == 0 && refs_pumped == 0) {
            const auto target = audio.play(next, 1, 0, true, true, 0, 0, 0);
            sample_b = step();
            const auto expected_b = static_cast<std::int16_t>(
                (static_cast<float>(amplitude_b) / 32768.0f) * 0.7071067811865475f * 32767.0f);
            std::uint32_t voice = 0;
            std::uint64_t handle = 0;
            played_b = target != 0 && sample_b == expected_b &&
                       audio.current_music(voice, handle) && voice == target && handle == next;
            audio.stop(target);
            step();
        }
        std::fprintf(stderr, "audio-pcm-reclaim %s: registered-B-after-pump=%d intact-B=%d "
                             "refs-B=%d->%d sample-B=%d played-B=%d\n",
                     scenario, registered, intact, refs_loaded, refs_pumped, sample_b, played_b);
        return count == 0 && remaining == 0 && refs_loaded == 0 && refs_pumped == 0 &&
               registered && intact && played_b;
    }

    bool verify_return(const char* b) {
        step(); // Apply the queued stop, then run the normal main-thread maintenance point.
        return observe_return("after-maintenance", b);
    }

    int invalid(const char* reason) const {
        std::fprintf(stderr, "INVALID audio-pcm-reclaim %s: %s\n", scenario, reason);
        return 2;
    }

    int fail(const char* reason) const {
        std::fprintf(stderr, "FAIL audio-pcm-reclaim %s: %s\n", scenario, reason);
        return 1;
    }

    int pass() const {
        std::fprintf(stderr, "PASS audio-pcm-reclaim %s\n", scenario);
        return 0;
    }
};

int check_stops(const char* scenario, bool scan_while_held, const char* a, const char* b) {
    pcm_case test(scenario, a);
    auto& audio = test.audio;
    const auto first = audio.play(test.old, 1, 0, true, true, 0, 0, 0);
    const auto last = audio.play(test.old, 1, 0, true, false, 0, 0, 0);
    if (first == 0 || last == 0 || first == last) { return test.invalid("no distinct voice IDs"); }
    test.step();
    if (!test.still_held(2)) { return test.fail("two mixer holders were not observed"); }
    if (!test.detach() || !test.still_held(2)) {
        return test.fail("unload did not detach just the public registration");
    }
    audio.stop(first);
    const auto solo = test.step();
    if (!test.still_held(1) || solo == 0) {
        return test.fail("return by the first voice interrupted the remaining holder");
    }

    if (scan_while_held) {
        const auto other = audio.load("during", b);
        std::fprintf(stderr, "audio-pcm-reclaim %s: old=%u during=%u ref=1 candidate=%d\n",
                     scenario, test.old_slot, slot_of(other), test.on_free_list());
        if (!test.still_held(1) || test.step() != solo) {
            return test.fail("allocation changed or reclaimed a still-held PCM");
        }
    }
    audio.stop(last);
    if (!test.verify_return(b)) {
        return test.fail("no release or reuse observed after the last holder returned");
    }
    return test.pass();
}

int check_pending_after_stop(const char* scenario, const char* a, const char* b) {
    pcm_case test(scenario, a);
    auto& audio = test.audio;
    const auto first = audio.play(test.old, 1, 0, true, true, 0, 0, 0);
    const auto sample_a = test.step();
    const auto& voice = (audio.*voices)[mixer::kSeVoices];
    if (first == 0 || sample_a == 0 || !test.mixing(first) || !test.still_held(1) ||
        !voice.active || voice.data != test.original_pcm()) {
        return test.invalid("old voice did not take ownership and mix A");
    }

    audio.stop(first);
    audio.commit();
    const auto target = audio.play(test.old, 1, 0, true, true, 0, 0, 0);
    const auto& staged = audio.*pending;
    const auto target_pending = [&] {
        return staged.size() == 1 && staged.front().id == target && staged.front().handle == test.old;
    };
    const auto sent_stop = inspect(audio.*send, send_probe{}, first);
    if (target == 0 || target == first || !target_pending() || staged.front().data != test.original_pcm() ||
        sent_stop.count != 1 || !sent_stop.has_target) {
        return test.invalid("stop was not the only sent command or the new play was not pending for A");
    }
    const auto refs_pending = test.refs();
    if (!test.detach() || !test.samples_intact() || !test.mixing(first)) {
        return test.fail("unload did not detach just the public registration");
    }
    const auto refs_detached = test.refs();

    // Run the old stop without submitting the new play or draining the stop receipt.
    const auto silence = test.mix();
    const auto stopped = inspect(audio.*recv, recv_probe{}, first);
    const auto remaining_send = inspect(audio.*send, send_probe{}, target);
    if (silence != 0 || remaining_send.count != 0 || stopped.count != 1 || !stopped.has_target ||
        test.mixing(first) || voice.active || voice.data != nullptr) {
        return test.invalid("the isolated stop did not clear the old mixer voice");
    }
    if (!target_pending()) { return test.fail("stop removed the unrelated pending play"); }
    const auto refs_stopped = test.refs();
    const bool intact_stopped = test.samples_intact();

    const auto other = audio.load("after-old-stop", b);
    const auto* replacement = (audio.*slots).at(slot_of(other)).get();
    if (replacement->samples.empty() || replacement->samples.front() != amplitude_b) {
        return test.invalid("new registration did not load fixture B");
    }
    const auto refs_loaded = test.refs();
    const bool intact_loaded = test.samples_intact();
    const bool reused_pcm = replacement == test.original_pcm();
    std::fprintf(stderr, "audio-pcm-reclaim %s: old=%u pending=%u stop-receipt=%d "
                         "refs=1->%d->%d->%d->%d intact-after-stop=%d intact-after-load=%d "
                         "B=%u reused-pcm=%d pending-after-load=%d\n",
                 scenario, test.old_slot, target, stopped.has_target, refs_pending, refs_detached, refs_stopped,
                 refs_loaded, intact_stopped, intact_loaded, slot_of(other), reused_pcm, target_pending());
    if (!intact_stopped || !intact_loaded || reused_pcm || !target_pending() ||
        staged.front().data != test.original_pcm()) {
        return test.fail("pending play lost its PCM after the old voice stopped");
    }

    if (refs_pending != 2 || refs_detached != 2 || refs_stopped != 1 || refs_loaded != 1) {
        return test.fail("pending ownership was not conserved across the isolated stop and load");
    }
    audio.commit();
    const auto sent_play = inspect(audio.*send, send_probe{}, target);
    if (sent_play.count != 1 || !sent_play.has_target || !staged.empty() || !test.still_held(1)) {
        return test.fail("commit did not preserve A for the pending play");
    }
    if (test.mix() != sample_a || !test.mixing(target) || !voice.active ||
        voice.data != test.original_pcm() || !test.still_held(1)) {
        return test.fail("pending play did not take over and mix A");
    }
    audio.stop(target);
    if (!test.verify_return(b) || voice.active) {
        return test.fail("no release or reuse observed after the new voice stopped");
    }
    return test.pass();
}

int check_send(const char* scenario, const char* a, const char* b) {
    pcm_case test(scenario, a);
    auto& audio = test.audio;
    const std::string_view path(scenario);
    const bool full = path == "send-full";
    const bool handoff = path == "send-handoff";
    const auto fill = full ? queue_capacity : queue_capacity - 1;
    // Fill the real queue without creating another owner of A or another music voice.
    for (std::size_t i = 0; i < fill; ++i) { audio.stop_all_se(); }
    audio.commit();
    const auto target = audio.play(test.old, 1, 0, true, true, 0, 0, 0);
    const auto& staged = audio.*pending;
    const auto target_pending = [&] { return staged.size() == 1 && staged.front().id == target; };
    if (target == 0 || !target_pending() || staged.front().handle != test.old ||
        staged.front().data != test.original_pcm()) {
        return test.invalid("target play did not enter pending");
    }
    const auto pending_refs = test.refs();
    // Keep A registered in the delivery control so it can reach the mixer even on 0.1.2.
    if (full && !test.detach()) { return test.fail("pending play prevented public detach"); }
    if (!target_pending()) { return test.fail("target left pending before it could be submitted"); }
    const auto before = inspect(audio.*send, send_probe{}, target);
    if (before.count != fill || before.has_target || test.mixing(target)) {
        return test.invalid("unexpected send occupancy before commit");
    }
    const bool intact = test.samples_intact();
    const auto* pcm = test.original_pcm();
    const auto staged_samples = pcm ? pcm->samples.size() : 0;
    const auto detached_refs = test.refs();
    audio.commit();
    const auto after = inspect(audio.*send, send_probe{}, target);
    const auto submitted_refs = test.refs();
    std::fprintf(stderr, "audio-pcm-reclaim %s: send=%zu->%zu target=%u transferred=%d pending=1->%zu "
                         "refs-pending=%d before-commit=%d samples=%zu intact=%d after-commit=%d\n",
                 scenario, before.count, after.count, target, after.has_target, staged.size(),
                 pending_refs, detached_refs, staged_samples, intact, submitted_refs);
    if (after.count != queue_capacity || after.has_target != (fill < queue_capacity) || !staged.empty()) {
        return test.invalid("target delivery did not match the available space");
    }
    if (!full) {
        if (handoff) {
            if (!test.detach()) { return test.fail("queued play prevented public detach"); }
            const auto queued = inspect(audio.*send, send_probe{}, target);
            if (!queued.has_target || queued.count != queue_capacity) {
                return test.fail("detaching the public resource removed a submitted play");
            }
            std::fprintf(stderr, "audio-pcm-reclaim %s: queued-when-detached=1 refs=%d intact=%d\n",
                         scenario, test.refs(), test.samples_intact());
            // Do not hand an unprotected, detached buffer to render_.
            if (!test.still_held(1)) { return test.fail("submitted play did not preserve A until mixer takeover"); }
        }
        if (pending_refs != 1 || detached_refs != 1 || submitted_refs != 1) {
            return test.fail("successful submission did not transfer the pending PCM ownership");
        }
        if (test.step() == 0 || !test.mixing(target) || !test.still_held(1)) {
            return test.fail("delivered target did not mix A");
        }
        if (!handoff && !test.detach()) { return test.fail("delivered play prevented public detach"); }
        audio.stop(target);
        if (!test.verify_return(b)) { return test.fail("mixer did not return the transferred PCM"); }
        return test.pass();
    }

    if (test.step() != 0 || test.mixing(target)) { return test.fail("discarded target reached the mixer"); }
    const bool returned = test.verify_return(b);
    std::fprintf(stderr, "audio-pcm-reclaim %s: active-after-pump=%d\n", scenario, audio.is_active(target));
    if (pending_refs != 1) { return test.fail("accepted play did not acquire exactly one PCM ownership"); }
    if (!intact || detached_refs != 1) { return test.fail("accepted play lost its PCM before commit"); }
    if (submitted_refs != 0) { return test.fail("send discard did not return the command ownership"); }
    if (!returned) { return test.fail("dropped play did not return its PCM"); }
    return test.pass();
}

int check_recv(const char* scenario, bool full, const char* a, const char* b) {
    pcm_case test(scenario, a);
    auto& audio = test.audio;
    constexpr std::uint32_t last_frame = wav_frames - 1;
    const auto fill = full ? queue_capacity : queue_capacity - 1;
    const auto marker = audio.load("marker", b);
    // Finish real SEs on an unrelated PCM. Leave the consumer idle until A ends.
    for (std::size_t i = 0; i < fill; ++i) {
        audio.play(marker, 1, 0, false, false, 0, 0, last_frame);
        audio.commit();
        test.mix<2>();
    }

    const auto target = audio.play(test.old, 1, 0, false, true, 0, 0, last_frame);
    audio.commit();
    const auto last_sample = test.mix();
    const auto before = inspect(audio.*recv, recv_probe{}, target);
    if (target == 0 || before.count != fill || before.has_target) {
        return test.invalid("unexpected receipt occupancy before A ends");
    }
    const auto& voice = (audio.*voices)[mixer::kSeVoices];
    if (last_sample == 0 || !test.mixing(target) || !test.still_held(1) || !voice.active ||
        voice.id != target || voice.data != test.original_pcm() || voice.pos != wav_frames) {
        return test.fail("target did not take ownership and mix A");
    }
    if (!test.detach() || !test.still_held(1)) { return test.fail("detach interrupted the target holder"); }
    const auto ended_sample = test.mix();
    const auto after = inspect(audio.*recv, recv_probe{}, target);
    std::fprintf(stderr, "audio-pcm-reclaim %s: recv=%zu->%zu target=%u delivered=%d refs-after-end=%d slot-active=%d\n",
                 scenario, before.count, after.count, target, after.has_target, test.refs(), voice.active);
    if (ended_sample != 0 || test.mixing(target) || voice.active || voice.id == target || voice.data != nullptr) {
        return test.fail("target did not finish and detach from the mixer slot");
    }
    if (after.count != queue_capacity || after.has_target != (fill < queue_capacity)) {
        return test.invalid("target receipt did not match the available space");
    }

    // Observe early reuse if eligible. A deferred implementation still gets its normal maintenance points.
    const bool early = test.refs() == 0 && test.on_free_list() && test.observe_return("before-pump", b);
    const bool returned = early || test.verify_return(b);
    if (early) { audio.pump(); }
    const auto drained = inspect(audio.*recv, recv_probe{}, target);
    std::fprintf(stderr, "audio-pcm-reclaim %s: recv-after-pump=%zu active-after-pump=%d\n",
                 scenario, drained.count, audio.is_active(target));
    if (drained.count != 0) { return test.invalid("receipt queue was not drained"); }
    if (!returned) { return test.fail("ended voice did not return its PCM"); }
    return test.pass();
}

int check_pending_full(const char* scenario, const char* a, const char* b) {
    pcm_case test(scenario, a);
    auto& audio = test.audio;
    for (int i = 0; i < mixer::kMaxPending; ++i) { audio.stop_all_se(); }
    const auto refs_before = test.refs();
    const auto target = audio.play(test.old, 1, 0, true, true, 0, 0, 0);
    const auto& staged = audio.*pending;
    const auto staged_count = staged.size();
    const bool present = std::any_of(staged.begin(), staged.end(),
                                     [&](const auto& c) { return c.id == target; });
    const auto refs_rejected = test.refs();
    const bool detached = test.detach();
    const auto refs_detached = test.refs();
    audio.commit();
    const auto queued = inspect(audio.*send, send_probe{}, target);
    const auto sample = test.mix();
    const auto refs_drained = test.refs();
    audio.pump();
    const bool returned = test.observe_return("after-pending-rejection", b);
    std::fprintf(stderr, "audio-pcm-reclaim %s: pending=%zu target=%u present=%d send=%zu "
                         "sent=%d refs=%d->%d->%d->%d returned=%d\n",
                 scenario, staged_count, target, present, queued.count, queued.has_target,
                 refs_before, refs_rejected, refs_detached, refs_drained, returned);
    if (target == 0 || staged_count != mixer::kMaxPending || present || !staged.empty() ||
        queued.count != queue_capacity || queued.has_target || sample != 0 || test.mixing(target)) {
        return test.invalid("pending overflow did not reject only the excess play");
    }
    if (refs_before != 0 || refs_rejected != 0 || refs_detached != 0 || refs_drained != 0) {
        return test.fail("rejected play acquired or leaked PCM ownership");
    }
    if (!detached || !returned) { return test.fail("rejected play kept the unregistered PCM alive"); }
    return test.pass();
}

int check_se_preempt(const char* scenario, const char* a, const char* b) {
    pcm_case test(scenario, a);
    auto& audio = test.audio;
    std::array<std::uint32_t, mixer::kSeVoices> ids{};
    for (auto& id : ids) { id = audio.play(test.old, 1, 0, true, false, 0, 0, 0); }
    const auto refs_pending = test.refs();
    audio.commit();
    const auto refs_sent = test.refs();
    const auto first_sample = test.mix();
    const auto refs_voices = test.refs();
    const auto& pool = audio.*voices;
    if (std::find(ids.begin(), ids.end(), 0) != ids.end() || first_sample == 0 ||
        !std::all_of(std::begin(pool), std::begin(pool) + mixer::kSeVoices,
                     [&](const auto& v) { return v.active && v.data == test.original_pcm(); })) {
        return test.invalid("SE pool did not fill with real voices of A");
    }
    const auto target = audio.play(test.old, 1, 0, true, false, 0, 0, 0);
    const auto refs_replacement_pending = test.refs();
    audio.commit();
    const auto queued = inspect(audio.*send, send_probe{}, target);
    const auto refs_replacement_sent = test.refs();
    if (target == 0 || queued.count != 1 || !queued.has_target || !test.detach() ||
        !test.samples_intact()) {
        return test.invalid("replacement did not reach the full SE pool with A intact");
    }
    const auto replacement_sample = test.mix();
    const auto refs_preempted = test.refs();
    const bool victim_gone = std::none_of(std::begin(pool), std::end(pool),
                                        [&](const auto& v) { return v.active && v.id == ids.front(); });
    const bool target_present = std::any_of(std::begin(pool), std::end(pool),
                                           [&](const auto& v) { return v.active && v.id == target &&
                                                                      v.data == test.original_pcm(); });
    const auto active_count = std::count_if(std::begin(pool), std::end(pool),
                                           [](const auto& v) { return v.active; });
    const bool intact = test.samples_intact();
    audio.stop_all_se();
    audio.commit();
    const auto silence = test.mix();
    const auto refs_stopped = test.refs();
    const bool clear = std::all_of(std::begin(pool), std::end(pool),
                                  [](const auto& v) { return !v.active && v.data == nullptr; });
    audio.pump();
    const bool returned = test.observe_return("after-SE-preemption", b);
    std::fprintf(stderr, "audio-pcm-reclaim %s: refs=%d->%d->%d->%d->%d->%d->%d "
                         "victim-gone=%d target-present=%d voices=%lld intact=%d returned=%d\n",
                 scenario, refs_pending, refs_sent, refs_voices, refs_replacement_pending,
                 refs_replacement_sent, refs_preempted, refs_stopped, victim_gone, target_present,
                 static_cast<long long>(active_count), intact, returned);
    if (!victim_gone || !target_present || active_count != mixer::kSeVoices ||
        replacement_sample == 0 || !intact) {
        return test.fail("SE preemption did not replace only the oldest voice and preserve A");
    }
    if (refs_pending != mixer::kSeVoices || refs_sent != mixer::kSeVoices ||
        refs_voices != mixer::kSeVoices || refs_replacement_pending != mixer::kSeVoices + 1 ||
        refs_replacement_sent != mixer::kSeVoices + 1 || refs_preempted != mixer::kSeVoices) {
        return test.fail("SE submission or preemption did not conserve PCM ownership");
    }
    if (silence != 0 || !clear || refs_stopped != 0 || !returned) {
        return test.fail("stopped SE voices did not return and release their PCM");
    }
    return test.pass();
}

int check_shutdown_holders(const char* scenario, const char* a) {
    pcm_case test(scenario, a);
    auto& audio = test.audio;
    const auto queued_handle = audio.load("queued", a);
    const auto staged_handle = audio.load("staged", a);
    const std::array<std::uintptr_t, 3> addresses{
        test.address,
        reinterpret_cast<std::uintptr_t>((audio.*slots).at(slot_of(queued_handle)).get()),
        reinterpret_cast<std::uintptr_t>((audio.*slots).at(slot_of(staged_handle)).get())};
    const auto first = audio.play(test.old, 1, 0, true, true, 0, 0, 0);
    const auto sample = test.step();
    const auto queued_id = audio.play(queued_handle, 1, 0, true, false, 0, 0, 0);
    audio.commit();
    const auto staged_id = audio.play(staged_handle, 1, 0, true, false, 0, 0, 0);
    const auto queued_before = inspect(audio.*send, send_probe{}, queued_id);
    const auto& staged = audio.*pending;
    const bool placed = first != 0 && queued_id != 0 && staged_id != 0 && sample != 0 &&
                        test.mixing(first) && queued_before.count == 1 && queued_before.has_target &&
                        staged.size() == 1 && staged.front().id == staged_id &&
                        staged.front().handle == staged_handle;
    std::array<int, 3> before{};
    std::array<std::vector<std::int16_t>, 3> samples_before{};
    for (std::size_t i = 0; i < addresses.size(); ++i) {
        const auto* pcm = find_pcm(audio, addresses[i]);
        before[i] = pcm ? pcm->refs.load() : -1;
        if (pcm) { samples_before[i] = pcm->samples; }
    }
    audio.unload("old");
    audio.unload("queued");
    audio.unload("staged");
    std::array<int, 3> unloaded{};
    std::array<bool, 3> unloaded_intact{};
    for (std::size_t i = 0; i < addresses.size(); ++i) {
        const auto* pcm = find_pcm(audio, addresses[i]);
        unloaded[i] = pcm ? pcm->refs.load() : -1;
        unloaded_intact[i] = pcm && pcm->frames == wav_frames &&
                             samples_before[i].size() == wav_frames * wav_channels &&
                             pcm->samples == samples_before[i];
    }
    // Even missing command holders must reach shutdown so its actual cleanup remains observable.
    audio.shutdown();
    audio.shutdown();
    std::array<int, 3> after{};
    std::array<std::size_t, 3> capacities{};
    std::array<bool, 3> destroyed{};
    bool released = true;
    for (std::size_t i = 0; i < addresses.size(); ++i) {
        const auto* pcm = find_pcm(audio, addresses[i]);
        destroyed[i] = pcm == nullptr;
        after[i] = pcm ? pcm->refs.load() : -1;
        capacities[i] = pcm ? pcm->samples.capacity() : 0;
        released &= !pcm || (after[i] == 0 && capacities[i] == 0);
    }
    const auto queued_after = inspect(audio.*send, send_probe{}, queued_id);
    const auto received_after = inspect(audio.*recv, recv_probe{}, first);
    const bool available = audio.available();
    const std::array<bool, 3> active{audio.is_active(first), audio.is_active(queued_id),
                                     audio.is_active(staged_id)};
    const auto& pool = audio.*voices;
    const auto active_count = std::count_if(std::begin(pool), std::end(pool),
                                           [](const auto& v) { return v.active || v.data != nullptr; });
    std::uint32_t music_voice = 0;
    std::uint64_t music_handle = 0;
    const bool music = audio.current_music(music_voice, music_handle);
    std::fprintf(stderr, "audio-pcm-reclaim %s: shutdown-called=2 placed=%d "
                         "refs-before=%d/%d/%d refs-unloaded=%d/%d/%d intact-unloaded=%d/%d/%d "
                         "refs-after=%d/%d/%d destroyed=%d/%d/%d "
                         "capacity-after=%zu/%zu/%zu pending=%zu send=%zu recv=%zu voices=%lld music=%d "
                         "available=%d active=%d/%d/%d\n",
                 scenario, placed, before[0], before[1], before[2], unloaded[0], unloaded[1], unloaded[2],
                 unloaded_intact[0], unloaded_intact[1], unloaded_intact[2], after[0], after[1], after[2],
                 destroyed[0], destroyed[1], destroyed[2], capacities[0], capacities[1], capacities[2],
                 staged.size(), queued_after.count, received_after.count, static_cast<long long>(active_count),
                 music, available, active[0], active[1], active[2]);
    if (!placed) { return test.invalid("voice/send/pending shutdown fixture was not established"); }
    const bool acquired = std::all_of(before.begin(), before.end(), [](int refs) { return refs == 1; });
    const bool held_after_unload =
        std::all_of(unloaded.begin(), unloaded.end(), [](int refs) { return refs == 1; }) &&
        std::all_of(unloaded_intact.begin(), unloaded_intact.end(), [](bool intact) { return intact; });
    const bool cleared = staged.empty() && queued_after.count == 0 && received_after.count == 0 &&
                         active_count == 0 && !music && !available && !active[0] && !active[1] && !active[2];
    if (!acquired || !held_after_unload || !cleared || !released) {
        return test.fail("shutdown holders: missing ownership before shutdown or uncleared holders/PCM storage");
    }
    return test.pass();
}

int check_thread_handoff(const char* scenario, const char* a, const char* b) {
    pcm_case test(scenario, a);
    auto& audio = test.audio;
    std::counting_semaphore<2> run{0};
    std::binary_semaphore done{0};
    std::int16_t mixed = 0;
    int renders = 0;
    std::jthread worker([&](std::stop_token stop) {
        std::stop_callback wake(stop, [&] { run.release(); });
        for (;;) {
            run.acquire();
            if (stop.stop_requested()) { return; }
            mixed = test.mix();
            ++renders;
            done.release();
        }
    });
    const auto render_once = [&] {
        run.release();
        done.acquire();
        return mixed;
    };
    const int result = [&] {
        const auto target = audio.play(test.old, 1, 0, true, true, 0, 0, 0);
        const auto refs_pending = test.refs();
        audio.commit();
        const auto queued = inspect(audio.*send, send_probe{}, target);
        const auto refs_sent = test.refs();
        const bool detached = test.detach();
        const auto refs_detached = test.refs();
        const bool intact = test.samples_intact();
        std::fprintf(stderr, "audio-pcm-reclaim %s: refs=%d->%d->%d queued=%d intact=%d renders=%d\n",
                     scenario, refs_pending, refs_sent, refs_detached, queued.has_target, intact, renders);
        if (target == 0 || queued.count != 1 || !queued.has_target || !(audio.*pending).empty()) {
            return test.invalid("thread handoff did not submit exactly the target play");
        }
        if (!detached || refs_pending != 1 || refs_sent != 1 || refs_detached != 1 || !intact) {
            return test.fail("thread handoff stopped before rendering an unprotected PCM");
        }
        const auto sample = render_once();
        const auto& voice = (audio.*voices)[mixer::kSeVoices];
        const auto delivered = inspect(audio.*send, send_probe{}, target);
        std::fprintf(stderr, "audio-pcm-reclaim %s: renders=%d sample=%d refs-takeover=%d\n",
                     scenario, renders, sample, test.refs());
        if (sample == 0 || delivered.count != 0 || !test.mixing(target) || !voice.active ||
            voice.data != test.original_pcm() || !test.still_held(1)) {
            return test.fail("audio worker did not take over exactly one ownership and mix A");
        }
        audio.stop(target);
        audio.commit();
        const auto silence = render_once();
        const auto refs_stopped = test.refs();
        const bool clear = !voice.active && voice.data == nullptr && !test.mixing(target);
        audio.pump();
        std::fprintf(stderr, "audio-pcm-reclaim %s: renders=%d refs-stop=%d clear=%d\n",
                     scenario, renders, refs_stopped, clear);
        if (silence != 0 || refs_stopped != 0 || !clear) {
            return test.fail("audio worker did not return the final PCM ownership");
        }
        return 0;
    }();
    worker.request_stop();
    worker.join();
    if (result != 0) { return result; }
    if (!test.observe_return("after-thread-stop", b)) {
        return test.fail("no release or safe registered B observed after the audio worker stopped");
    }
    return test.pass();
}

}  // namespace

int main(int argc, char** argv) {
    const auto scenario = argc == 4 ? std::string_view(argv[1]) : std::string_view{};
    if (scenario == "wait-until-return" || scenario == "scan-while-held") {
        return check_stops(argv[1], scenario == "scan-while-held", argv[2], argv[3]);
    }
    if (scenario == "pending-after-stop") {
        return check_pending_after_stop(argv[1], argv[2], argv[3]);
    }
    if (scenario == "pending-full") { return check_pending_full(argv[1], argv[2], argv[3]); }
    if (scenario == "se-preempt") { return check_se_preempt(argv[1], argv[2], argv[3]); }
    if (scenario == "shutdown-holders") { return check_shutdown_holders(argv[1], argv[2]); }
    if (scenario == "thread-handoff") { return check_thread_handoff(argv[1], argv[2], argv[3]); }
    if (scenario == "send-room" || scenario == "send-full" || scenario == "send-handoff") {
        return check_send(argv[1], argv[2], argv[3]);
    }
    if (scenario == "recv-room" || scenario == "recv-full") {
        return check_recv(argv[1], scenario == "recv-full", argv[2], argv[3]);
    }
    std::fputs("Usage: audio_pcm_reclaim wait-until-return|scan-while-held|pending-after-stop|send-room|send-full|send-handoff|recv-room|recv-full|pending-full|se-preempt|shutdown-holders|thread-handoff A.wav B.wav\n", stderr);
    return 2;
}
