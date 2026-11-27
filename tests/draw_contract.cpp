#include "draw/renderer.hpp"
#include "diagnostics/diagnostics.hpp"
#include "engine/engine.hpp"
#include "log/log.hpp"
#include "platform/paths.hpp"
#include "script/state.hpp"
#include "time/frame.hpp"

#include <SDL3/SDL_opengl.h>
#include <SDL3/SDL_video.h>
#include <luajit-2.1/lua.hpp>

#include <array>
#include <cstdlib>
#include <cstdio>
#include <initializer_list>
#include <limits>
#include <string>

namespace {
using rgb = std::array<GLubyte, 3>;
constexpr rgb red{255, 0, 0}, blue{0, 0, 255}, green{0, 255, 0}, black{0, 0, 0}, cyan{0, 255, 255};
constexpr int width = 640, height = 480;
struct sample { // Final output pixels, OpenGL origin at bottom left.
    const char* name;
    int x, y;
    rgb expected;
    int tolerance = 0;
};

std::string first_failure;
std::string failed_names;

void receipt(const char* name, bool ok, const char* detail) {
    const std::string message = std::string(ok ? "PASS " : "FAIL ") + name + " | " + detail;
    wag::log::record("draw-contract", message);
    if (!ok) {
        if (first_failure.empty()) first_failure = message;
        if (!failed_names.empty()) failed_names += "; ";
        failed_names += name;
    }
}

void check_light_stats(wag::draw::renderer& r, const char* name,
                       std::uint32_t lights, std::uint64_t fill) {
    const auto stats = r.take_light_stats();
    char detail[160];
    std::snprintf(detail, sizeof(detail), "lights=%u fill=%llu expected=%u/%llu",
                  stats.lights, static_cast<unsigned long long>(stats.fill_px),
                  lights, static_cast<unsigned long long>(fill));
    receipt(name, stats.lights == lights && stats.fill_px == fill, detail);
}

// Test-only observation; never rebind the target to repair a failed pass.
int draw_target(lua_State* L) {
    GLint current = -1;
    glGetIntegerv(GL_DRAW_FRAMEBUFFER_BINDING, &current);
    const GLenum error = glGetError();
    if (lua_gettop(L) == 0) {
        if (error != GL_NO_ERROR) return luaL_error(L, "read draw FBO: GL error %d", int(error));
        lua_pushinteger(L, current);
        return 1;
    }
    const auto before = static_cast<int>(luaL_checkinteger(L, 2));
    char detail[80];
    std::snprintf(detail, sizeof(detail), "FBO before=%d after=%d gl=0x%x", before, current, unsigned(error));
    receipt(luaL_checkstring(L, 1), before > 0 && before == current && error == GL_NO_ERROR, detail);
    return 0;
}

int set_blend(lua_State* L) {
    if (lua_toboolean(L, 1)) {
        glEnable(GL_BLEND);
    } else {
        glDisable(GL_BLEND);
    }
    return 0;
}

// Main normally queues before Ext. Reverse one pair inside Main to distinguish stage from FIFO.
int draw_as_ext(lua_State* L) {
    auto* renderer = static_cast<wag::draw::renderer*>(lua_touserdata(L, lua_upvalueindex(1)));
    renderer->set_collect_stage(wag::draw::collect_stage_ext);
    const int status = lua_pcall(L, 0, 0, 0);
    renderer->set_collect_stage(wag::draw::collect_stage_scene);
    return status == 0 ? 0 : lua_error(L);
}

void poison_back_buffer() {
    // No observation relies on back-buffer contents surviving a swap.
    glDrawBuffer(GL_BACK);
    glDisable(GL_SCISSOR_TEST);
    glClearColor(1.0f, 0.0f, 1.0f, 1.0f);
    glClear(GL_COLOR_BUFFER_BIT);
}

void read_pixels(std::initializer_list<sample> samples) {
    glReadBuffer(GL_BACK);
    for (const auto& item : samples) {
        GLubyte rgba[4] = {};
        glReadPixels(item.x, item.y, 1, 1, GL_RGBA, GL_UNSIGNED_BYTE, rgba);
        const GLenum error = glGetError();
        bool ok = error == GL_NO_ERROR;
        for (std::size_t c = 0; c < item.expected.size(); ++c) {
            ok &= std::abs(int(rgba[c]) - int(item.expected[c])) <= item.tolerance;
        }
        char detail[144];
        std::snprintf(detail, sizeof(detail), "rgb=%u,%u,%u expected=%u,%u,%u tol=%d pixel=%d,%d gl=0x%x",
                      unsigned(rgba[0]), unsigned(rgba[1]), unsigned(rgba[2]), unsigned(item.expected[0]),
                      unsigned(item.expected[1]), unsigned(item.expected[2]), item.tolerance, item.x, item.y, unsigned(error));
        receipt(item.name, ok, detail);
    }
}

void snapshot(wag::draw::renderer& r, std::initializer_list<sample> samples, int output_height = height) {
    if (!r.has_staged_snapshot()) {
        receipt(samples.begin()->name, false, "snapshot missing");
        return;
    }
    poison_back_buffer();
    r.redraw_last_frame(width, output_height);
    read_pixels(samples);
}

void check_blend(const char* name, bool expected) {
    const bool enabled = glIsEnabled(GL_BLEND) == GL_TRUE;
    const GLenum error = glGetError();
    char detail[64];
    std::snprintf(detail, sizeof(detail), "GL_BLEND=%d expected=%d gl=0x%x", int(enabled), int(expected), unsigned(error));
    receipt(name, enabled == expected && error == GL_NO_ERROR, detail);
}

void check_light_cycle(const wag::draw::renderer::light_stats_snapshot& s, const char* name, unsigned lights,
                       std::uint64_t fill, unsigned bands, unsigned commits,
                       bool over_lights = false, bool over_fill = false, bool over_commits = false) {
    const double ratio = static_cast<double>(fill) / (wag::light::map_width * wag::light::map_height);
    char detail[220];
    std::snprintf(detail, sizeof(detail), "lights=%u fill=%llu bands=%u commits=%u over(lights/fill/commits)=%d/%d/%d ratio=%.12g",
                  s.lights, static_cast<unsigned long long>(s.fill_px), s.bands, s.commits,
                  int(s.over_lights), int(s.over_fill), int(s.over_commits), s.fill_ratio);
    receipt(name, s.lights == lights && s.fill_px == fill && s.fill_ratio == ratio &&
                  s.bands == bands && s.commits == commits && s.over_lights == over_lights &&
                  s.over_fill == over_fill && s.over_commits == over_commits, detail);
}

bool set_client(wag::engine& engine, bool restore) {
    auto* L = engine.script().raw();
    lua_getglobal(L, "draw_contract_client");
    lua_pushboolean(L, restore);
    if (lua_pcall(L, 1, 0, 0) == 0) return true;
    receipt("change real client size", false, lua_tostring(L, -1));
    lua_pop(L, 1);
    return false;
}

// Count actual GL geometry, independently of the renderer's light statistics.
GLuint check_frame_primitives(wag::time::frame_pipeline& pipeline, wag::engine& engine,
                              const char* name, bool expect_geometry) {
    const auto gen = reinterpret_cast<PFNGLGENQUERIESPROC>(SDL_GL_GetProcAddress("glGenQueries"));
    const auto begin = reinterpret_cast<PFNGLBEGINQUERYPROC>(SDL_GL_GetProcAddress("glBeginQuery"));
    const auto end = reinterpret_cast<PFNGLENDQUERYPROC>(SDL_GL_GetProcAddress("glEndQuery"));
    const auto result = reinterpret_cast<PFNGLGETQUERYOBJECTUIVPROC>(SDL_GL_GetProcAddress("glGetQueryObjectuiv"));
    const auto remove = reinterpret_cast<PFNGLDELETEQUERIESPROC>(SDL_GL_GetProcAddress("glDeleteQueries"));
    if (!gen || !begin || !end || !result || !remove) {
        receipt(name, false, "GL 3.3 query entry missing");
        pipeline.run_one_frame(engine);
        return 0;
    }
    GLuint query = 0, primitives = 0;
    gen(1, &query);
    begin(GL_PRIMITIVES_GENERATED, query);
    pipeline.run_one_frame(engine);
    end(GL_PRIMITIVES_GENERATED);
    result(query, GL_QUERY_RESULT, &primitives);
    remove(1, &query);
    const auto error = glGetError();
    char detail[80];
    std::snprintf(detail, sizeof(detail), "primitives=%u gl=0x%x", primitives, unsigned(error));
    receipt(name, error == GL_NO_ERROR && (primitives != 0) == expect_geometry, detail);
    return primitives;
}

void check_native_light_limits(wag::engine& engine) {
    auto& r = engine.renderer();
    const auto start = [&] {
        r.begin_frame(engine.viewport().get_transform(), engine.viewport().get_viewport(),
                      engine.window().get_frame_geometry());
    };
    const auto add = [&](unsigned count, float radius) {
        wag::light::light light;
        light.radius = radius;
        for (unsigned i = 0; i < count; ++i) r.light_add(light);
    };
    const auto commit = [&] {
        std::string err;
        if (!r.light_band_declare("native", 0, 0, err) || !r.light_commit("native", err))
            receipt("native light commit", false, err.c_str());
    };
    const auto finish = [&] {
        r.end_frame();
        r.present_frame();
    };

    start(); add(256, 2); finish();
    check_light_cycle(r.take_light_stats(), "default 256 below warning", 256, 768, 0, 0);
    start(); add(257, 2); finish();
    check_light_cycle(r.take_light_stats(), "default 257 counts lights", 257, 771, 0, 0);
    start(); add(257, 2); commit(); finish();
    check_light_cycle(r.take_light_stats(), "explicit 257 does not warn again", 257, 771, 1, 1);
    constexpr auto limit = std::numeric_limits<std::uint64_t>::max();
    start(); add(1, 4.0e9f); finish();
    check_light_cycle(r.take_light_stats(), "large representable fill", 1, 12'566'370'614'359'173'120ull, 0, 0);
    start(); add(2, 4.0e9f); finish();
    check_light_cycle(r.take_light_stats(), "within-pass fill saturates", 2, limit, 0, 0);
    start(); add(1, 4.0e9f); commit(); add(1, 4.0e9f); finish();
    check_light_cycle(r.take_light_stats(), "cross-pass fill saturates", 1, limit, 1, 1);
    start(); add(1, 8.0e9f); finish();
    check_light_cycle(r.take_light_stats(), "single light fill saturates", 1, limit, 0, 0);
    start(); add(2, 3); finish();
    check_light_cycle(r.take_light_stats(), "native next frame rounds each light", 2, 14, 0, 0);
}

void run_contract(wag::engine& engine) {
    wag::time::frame_pipeline pipeline;
    auto& r = engine.renderer();
    pipeline.run_one_frame(engine); // Apply the geometry requests, without warming any light target.
    receipt("no implicit snapshot", !r.has_staged_snapshot(), "configuration frame, no request");
    const auto output = engine.window().get_pixel_size();
    if (output.w != width || output.h != height) {
        char detail[96];
        std::snprintf(detail, sizeof(detail), "requested %dx%d, actual %.0fx%.0f", width, height, output.w, output.h);
        receipt("fixture output size", false, detail);
        return;
    }

    pipeline.run_one_frame(engine); // First selected light in the process.
    snapshot(r, {{"draw after cold light", 320, 240, red}});

    pipeline.run_one_frame(engine); // Warm light target; exercise all legacy order cases independently.
    check_blend("frame present restores blend", true);
    // Logical (-320,-120)..(320,120) fills 320x120; its final box is [0,640)x[120,360).
    // These literal output coordinates do not reuse the renderer's transform or present box.
    snapshot(r, {
        {"stage blue", 40, 240, blue}, {"stage red (Ext queued first)", 80, 240, red},
        {"layer blue", 120, 240, blue}, {"layer red", 160, 240, red},
        {"z blue", 200, 240, blue}, {"z red", 240, 240, red},
        {"empty light band blue", 280, 240, blue}, {"empty light band red", 320, 240, red},
        {"selected light band red", 480, 240, red}, {"selected light band blue", 520, 240, blue},
        {"killed before collect", 360, 240, black}, {"collected before write, kill and unload", 400, 240, green},
        {"moved after collect", 440, 240, black},
        {"snapshot upper marker", 320, 288, red}, {"snapshot lower mirror", 320, 192, black},
        {"lower bar", 20, 119, black}, {"lower scene edge", 20, 120, red},
        {"upper scene edge", 20, 359, red}, {"upper bar", 20, 360, black},
        {"nearest red edge", 31, 140, red}, {"nearest blue edge", 32, 140, blue},
        {"letterbox corner source upper", 632, 356, red}, {"letterbox corner source lower", 632, 348, black},
    });
    if (!r.has_staged_snapshot()) return; // Do not turn missing input into a Lua resource error.

    pipeline.run_one_frame(engine); // Public snapshot -> image -> draw; stretch now fills the former bars.
    snapshot(r, {
        {"crop upper red", 504, 416, red}, {"crop lower black", 504, 384, black},
        {"next frame alpha red over blue", 160, 400, {128, 0, 127}, 1},
        {"stretch fills former bar", 20, 40, red},
        {"linear red edge", 31, 40, {191, 0, 64}, 1}, {"linear blue edge", 32, 40, {64, 0, 191}, 1},
        {"letterbox corner copy upper", 568, 416, red}, {"letterbox corner copy lower", 568, 384, black},
        {"stretch corner source upper", 632, 472, black}, {"stretch corner source lower", 632, 456, red},
    });

    pipeline.run_one_frame(engine); // No new capture. Re-present the live scene before reading the old snapshot.
    poison_back_buffer();
    r.present_frame();
    // This letterboxed frame draws the crop of frame 4's stretched output.
    read_pixels({{"stretch corner copy upper", 568, 328, black}, {"stretch corner copy lower", 568, 312, red},
                 {"uncaptured live upper bar", 504, 416, black}});
    snapshot(r, {{"unrequested frame retains previous output", 504, 416, red}});

    pipeline.run_one_frame(engine); // Cold band mask, matching spaces, letterbox.
    snapshot(r, {{"cold self_only member", 416, 272, cyan}, {"cold self_only nonmember", 384, 272, blue}});
    check_light_stats(r, "warm light fill recorded", 1, 1256);

    pipeline.run_one_frame(engine);
    snapshot(r, {{"different spaces member", 416, 304, cyan}, {"different spaces nonmember", 384, 304, blue},
                 {"no light at doubled x", 512, 304, blue}});
    check_light_stats(r, "next frame light fill retained", 1, 1256);
    // Report, do not bless a particular mapping for a crop after an uncaptured mode change.
    // Capture-time geometry yields black/red; the newer letterbox samples blue/blue.
    for (const int y : {416, 384}) {
        GLubyte rgba[4] = {};
        glReadPixels(568, y, 1, 1, GL_RGBA, GL_UNSIGNED_BYTE, rgba);
        const GLenum error = glGetError();
        char detail[112];
        std::snprintf(detail, sizeof(detail), "OBS stale corner pixel=568,%d rgb=%u,%u,%u gl=0x%x", y,
                      unsigned(rgba[0]), unsigned(rgba[1]), unsigned(rgba[2]), unsigned(error));
        wag::log::record("draw-contract", detail);
        if (error != GL_NO_ERROR) receipt("stale corner readback", false, detail);
    }

    pipeline.run_one_frame(engine);
    snapshot(r, {{"draw after render-hook crop", 320, 240, red}});
    check_light_stats(r, "no lights clears frame statistics", 0, 0);

    // Exercise both incoming states only after the ordinary next-frame alpha test.
    glDisable(GL_BLEND);
    r.present_frame();
    check_blend("present preserves disabled blend", false);
    glEnable(GL_BLEND);
    r.present_frame();
    check_blend("present preserves enabled blend", true);

    // One setter in frame 9. World x=96 projects to output x=416 with l=-320,
    // then to 352 with l=-256. Check both positions in each staged output.
    pipeline.run_one_frame(engine);
    snapshot(r, {{"viewport request frame old position lit", 416, 240, cyan},
                 {"viewport request frame new position dark", 352, 240, black}});
    pipeline.run_one_frame(engine);
    snapshot(r, {{"viewport next frame new position lit", 352, 240, cyan},
                 {"viewport next frame old position dark", 416, 240, black}});

    pipeline.run_one_frame(engine);
    snapshot(r, {{"even light edge", 160, 240, cyan}, {"even below light edge", 160, 239, black},
                 {"even mask edge", 480, 240, cyan}, {"even below mask edge", 480, 239, black}});
    check_light_stats(r, "light fill accumulates across bands", 1, 392);
    pipeline.run_one_frame(engine);
    snapshot(r, {{"odd light edge", 160, 240, cyan}, {"odd below light edge", 160, 239, black},
                 {"odd mask edge", 480, 240, cyan}, {"odd below mask edge", 480, 239, black}}, 481);

    // At 640x481 the 320x120 logical box spans the full width. Row 240 cuts
    // through the middle of the tiles. Sample both the overlaps and the exposed strips.
    pipeline.run_one_frame(engine);
    snapshot(r, {{"container higher layer wins", 104, 240, red}, {"container lower layer strip", 120, 240, blue},
                 {"container higher z wins", 216, 240, blue}, {"container lower z strip", 232, 240, red},
                 {"container before cut strip", 328, 240, red}, {"container after cut wins", 344, 240, blue},
                 {"container after cut strip", 360, 240, blue}, {"reuse destination initially empty", 496, 240, black}}, 481);
    pipeline.run_one_frame(engine);
    snapshot(r, {{"retired slot old position clear", 328, 240, black},
                 {"reused slot next frame visible", 496, 240, blue},
                 {"logic emit left no queued tile", 528, 240, black},
                 {"render emit drew moved tile", 576, 240, red}}, 481);
    pipeline.run_one_frame(engine);
    check_light_stats(r, "default light pass records warm statistics", 2, 2512);
    pipeline.run_one_frame(engine);
    snapshot(r, {{"quad after full batch survives", 220, 240, blue}}, 481);
    pipeline.run_one_frame(engine);
    snapshot(r, {{"texture change at full batch survives", 220, 240, red}}, 481);
    pipeline.run_one_frame(engine);
    snapshot(r, {{"sorted equal key red then blue", 60, 240, {64,0,128}, 1},
                 {"sorted equal key blue then red", 140, 240, {128,0,64}, 1},
                 {"sort source precedes blend", 220, 240, blue},
                 {"sort blend precedes sequence", 300, 240, {255,0,255}},
                 {"sort does not group textures", 404, 240, red},
                 {"sorted texture exposed strip", 388, 240, blue}}, 481);
    pipeline.run_one_frame(engine);
    snapshot(r, {{"sorted item 2048", 60, 240, red}, {"sorted item 2049", 140, 240, blue},
                 {"sorted item 65535", 220, 240, blue}, {"sorted item 65536", 300, 240, red},
                 {"source index 65535", 460, 240, blue}, {"source index 65536", 540, 240, red},
                 {"short sorted segment after long reverse", 396, 240, red}}, 481);
    pipeline.run_one_frame(engine);
    check_blend("frame preserves disabled blend after hook", false);
    pipeline.run_one_frame(engine);
    check_blend("frame preserves enabled blend after hook", true);
    pipeline.run_one_frame(engine);
    check_blend("default light pass enables blend before present", true);

    pipeline.run_one_frame(engine);
    check_light_cycle(r.last_light_stats(), "active lights before sleep", 2, 2512, 2, 1);
    if (!set_client(engine, false)) return;
    pipeline.run_one_frame(engine);
    check_light_cycle(r.last_light_stats(), "idle sleep records zero work", 0, 0, 0, 0);
    check_frame_primitives(pipeline, engine, "rejected sleep commit generated no primitives", false);
    check_light_cycle(r.last_light_stats(), "rejected sleep commit left counters unchanged", 0, 0, 0, 0);
    const auto pending = r.light_count();
    receipt("rejected sleep commit retained light", pending == 1, std::to_string(pending).c_str());
    if (!set_client(engine, true)) return;
    const auto restored = check_frame_primitives(pipeline, engine, "restored frame generated primitives", true);
    check_light_cycle(r.last_light_stats(), "restored frame counted only legal light work", 2, 480, 2, 2);
    snapshot(r, {{"retained green light drawn by restored band", 336, 240, green},
                 {"no replay of rejected light over blue", 304, 240, blue}});
    pipeline.run_one_frame(engine);
    check_light_cycle(r.last_light_stats(), "active ninth commit warns before tenth",
                      1, 10'178'760, 11, 11, false, false, true);
    if (!set_client(engine, false)) return;
    pipeline.run_one_frame(engine);
    check_light_cycle(r.last_light_stats(), "empty sleep commit counts without light work", 0, 0, 1, 1);
    if (!set_client(engine, true)) return;
    pipeline.run_one_frame(engine);
    check_light_cycle(r.last_light_stats(), "active fill warning survives default 257",
                      257, 20'358'291, 2, 2, false, true);
    pipeline.run_one_frame(engine);
    check_light_cycle(r.last_light_stats(), "first explicit 257 warns before default 300",
                      300, 1671, 1, 1, true);
    const auto control = check_frame_primitives(pipeline, engine, "control frame generated primitives", true);
    char detail[80];
    std::snprintf(detail, sizeof(detail), "restored=%u control=%u", restored, control);
    receipt("recovery matches control without rejected commit", restored == control && control != 0, detail);
    check_native_light_limits(engine);
}
} // namespace

int main() {
    const auto root = wag::platform::executable_dir();
    wag::log::init(root, false, wag::log::mode::non_interactive);
    wag::paths::set_install_root(root);
    wag::diagnostics::set_enabled(true);
    if (const char* dir = std::getenv("WAG_DRAW_CONTRACT_DIAGNOSTICS")) {
        wag::diagnostics::set_output_dir(dir);
    }
    wag::engine engine;
    engine.set_focus_pause(false);
    wag::boot_sequence(engine);
    wag::script::publish_install_root(engine.script(), root);
    wag::script::prepend_package_path(engine.script(), root + "/Luminosa");
    auto* L = engine.script().raw();
    lua_pushlightuserdata(L, &engine.renderer());
    lua_pushcclosure(L, draw_as_ext, 1);
    lua_setglobal(L, "draw_contract_as_ext");
    lua_pushcfunction(L, draw_target);
    lua_setglobal(L, "draw_contract_target");
    lua_pushcfunction(L, set_blend);
    lua_setglobal(L, "draw_contract_set_blend");

    const bool ready = wag::script::run_script_file(engine.script(), root + "/Luminosa/WagLib/init.lua") &&
                       engine.frame_loop_requested();
    if (ready) {
        run_contract(engine);
    }
    wag::shutdown_sequence(engine);
    const bool window_created = engine.window().is_created();
    const bool has_context = engine.renderer().has_context();
    receipt("shutdown cleared window", !window_created, window_created ? "is_created=true" : "is_created=false");
    receipt("shutdown cleared render context", !has_context, has_context ? "has_context=true" : "has_context=false");
    // The shared package runner prints only a log tail on nonzero exit.
    if (!first_failure.empty()) {
        wag::log::record("draw-contract", "failed checks: " + failed_names);
        wag::log::record("draw-contract", "first failure: " + first_failure);
    }
    wag::log::shutdown();
    return ready && first_failure.empty() ? 0 : 1;
}
