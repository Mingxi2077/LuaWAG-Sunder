#include "rng/rng.hpp"

#include <cstdint>
#include <iostream>
#include <limits>
#include <string_view>

namespace {
int failures = 0;
constexpr auto kMin = std::numeric_limits<std::int64_t>::min();
constexpr auto kMax = std::numeric_limits<std::int64_t>::max();

void check(bool ok, const char* name) {
    if (!ok) {
        ++failures;
        std::cerr << "FAIL rng-contract native " << name << std::endl;
    }
}

void state_is(wag::rng::registry& r, std::uint64_t h, std::uint32_t lo,
              std::uint32_t hi, const char* name) {
    std::uint32_t got_lo = 0, got_hi = 0;
    check(r.get_state(h, got_lo, got_hi) && got_lo == lo && got_hi == hi, name);
}

void integer_case(wag::rng::registry& r, std::uint64_t h, const char* name,
                  std::int64_t lo, std::int64_t hi, std::int64_t want,
                  std::uint32_t state_lo = 0, std::uint32_t state_hi = 0) {
    check(r.set_state(h, state_lo, state_hi), "set integer start state");
    std::cout << "rng-contract native case=" << name << std::endl;
    std::int64_t got = 0;
    const bool ok = r.next_int(h, lo, hi, got);
    if (!ok || got != want || got < lo || got > hi) {
        ++failures;
        std::cerr << "FAIL rng-contract native " << name << " got=" << got
                  << " want=" << want << " ok=" << ok << std::endl;
    }
    const std::uint64_t next = ((static_cast<std::uint64_t>(state_hi) << 32) |
                               state_lo) + 0x9e3779b97f4a7c15ULL;
    state_is(r, h, static_cast<std::uint32_t>(next),
             static_cast<std::uint32_t>(next >> 32), "integer consumes one draw");
}

void ordinary() {
    wag::rng::registry r;
    r.set_master_seed(0);
    // Fixed seed/slot vectors also catch changes to the two derivation draws.
    constexpr std::uint64_t initial[] = {
        0x06c45d188009454fULL, 0xf88bb8a8724c81ecULL, 0x1b39896a51a8749bULL,
    };
    for (std::uint32_t i = 0; i < 3; ++i) {
        const auto h = r.new_stream(i);
        check(h != 0, "create fixed slot");
        state_is(r, h, static_cast<std::uint32_t>(initial[i]),
                 static_cast<std::uint32_t>(initial[i] >> 32), "seed/slot vector");
    }
    check(r.new_stream(3) == 0, "reject invalid slot");
    const auto h = r.new_stream(0);
    const auto sibling = r.new_stream(0);
    check(h != sibling, "same-slot handles remain independent");
    check(r.set_state(h, 0, 0), "set zero state");
    state_is(r, sibling, 0x8009454fU, 0x06c45d18U, "sibling unaffected");

    // Standard splitmix64 vectors from state zero; expectations are literals.
    constexpr std::uint32_t u32[] = {
        0xe220a839U, 0x6e789e6aU, 0x06c45d18U, 0xf88bb8a8U,
    };
    for (const auto want : u32) {
        std::uint32_t got = 0;
        check(r.next_u32(h, got) && got == want, "uint32 vector");
    }
    check(r.set_state(h, 0, 0), "reset float state");
    double value = 0.0;
    check(r.next_float(h, value) && value == 7956156453446585.0 / 9007199254740992.0,
          "float vector");
    state_is(r, h, 0x7f4a7c15U, 0x9e3779b9U, "float consumes one draw");

    integer_case(r, h, "ordinary", -10, 10, 6);
    integer_case(r, h, "uint32-width", 0, 4294967295LL, 2065550767LL);
    integer_case(r, h, "lua-exact-width", -9007199254740991LL,
                 9007199254740991LL, 184964832153912LL);
    integer_case(r, h, "low-int64", kMin, kMin + 10, kMin + 1);
    integer_case(r, h, "high-int64", kMax - 10, kMax, kMax - 9);
    integer_case(r, h, "singleton-min", kMin, kMin, kMin);
    integer_case(r, h, "singleton-max", kMax, kMax, kMax);

    check(r.set_state(h, 0x89abcdefU, 0xfedcba98U), "set roundtrip state");
    state_is(r, h, 0x89abcdefU, 0xfedcba98U, "roundtrip words");
    std::uint32_t first = 0, second = 0;
    check(r.next_u32(h, first), "roundtrip first draw");
    check(r.set_state(h, 0x89abcdefU, 0xfedcba98U), "restore roundtrip state");
    check(r.next_u32(h, second) && first == second, "roundtrip repeats draw");
    check(r.set_state(h, 0xffffffffU, 0xffffffffU), "set max words");
    state_is(r, h, 0xffffffffU, 0xffffffffU, "roundtrip max words");
    std::int64_t untouched = 123;
    check(!r.next_int(h, 1, 0, untouched) && untouched == 123, "reject reversed range");
    state_is(r, h, 0xffffffffU, 0xffffffffU, "rejection does not consume");
    r.reset();
    check(!r.next_int(h, 0, 1, untouched), "reset invalidates handle");
    check(r.new_stream(0) != h, "reset does not recycle handle");
}

void wide() {
    wag::rng::registry r;
    const auto h = r.new_stream(0);
    integer_case(r, h, "wide-symmetric", -4611686018427387904LL,
                 4611686018427387904LL, 2459150361376443822LL);
    integer_case(r, h, "wide-negative", kMin, 0, -2152535657050944082LL);
    integer_case(r, h, "wide-positive", -1, kMax, 7070836379803831725LL);
    // These restored states produce raw 0 and UINT64_MAX respectively.
    integer_case(r, h, "wide-low-endpoint", kMin, 0, kMin,
                 0x80b583ebU, 0x61c88646U);
    integer_case(r, h, "wide-high-offset", kMin, 0, -2,
                 0x7b2131abU, 0x31628af6U);
}

void full() {
    wag::rng::registry r;
    const auto h = r.new_stream(0);
    integer_case(r, h, "full", kMin, kMax, 7070836379803831727LL);
    integer_case(r, h, "full-low-endpoint", kMin, kMax, kMin,
                 0x80b583ebU, 0x61c88646U);
    integer_case(r, h, "full-high-endpoint", kMin, kMax, kMax,
                 0x7b2131abU, 0x31628af6U);
}
} // namespace

int main(int argc, char** argv) {
    const std::string_view mode = argc == 1 ? "all" : argv[1];
    if (argc > 2 || (mode != "all" && mode != "ordinary" && mode != "wide" && mode != "full")) {
        std::cerr << "usage: rng_contract [ordinary|wide|full|all]" << std::endl;
        return 2;
    }
    if (mode == "all" || mode == "ordinary") ordinary();
    if (mode == "all" || mode == "wide") wide();
    if (mode == "all" || mode == "full") full();
    std::cout << (failures == 0 ? "PASS" : "FAIL") << " rng-contract native mode="
              << mode << " failures=" << failures << std::endl;
    return failures == 0 ? 0 : 1;
}
