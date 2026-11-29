#include "draw/gl_api.hpp"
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

using gl = wag::draw::gl_api;
gl::uint_t foreign_vao = 0, foreign_buffers[2]{};
constexpr std::array<GLuint, 4> sentinel{0x2468ace0u, 0xdeadbeefu, 0x13579bdfu, 0xabcdef01u};

int bind_foreign_buffers(lua_State* L) {
    gl::gen_vertex_arrays(1, &foreign_vao);
    gl::gen_buffers(2, foreign_buffers);
    gl::use_program(0);
    gl::bind_vertex_array(foreign_vao);
    gl::bind_buffer(GL_ARRAY_BUFFER, foreign_buffers[0]);
    gl::buffer_data(GL_ARRAY_BUFFER, sizeof(sentinel), sentinel.data(), GL_STATIC_DRAW);
    gl::bind_buffer(GL_ELEMENT_ARRAY_BUFFER, foreign_buffers[1]);
    gl::buffer_data(GL_ELEMENT_ARRAY_BUFFER, sizeof(sentinel), sentinel.data(), GL_STATIC_DRAW);
    const auto err = glGetError();
    if (err != GL_NO_ERROR) return luaL_error(L, "foreign buffer setup: GL error %d", int(err));
    return 0; // Deliberately leave all three bound for the upcoming scene submission.
}

void check_foreign_buffers() {
    GLint previous_vao = 0, previous_copy = 0, attached = 0;
    glGetIntegerv(GL_VERTEX_ARRAY_BINDING, &previous_vao);
    glGetIntegerv(GL_COPY_READ_BUFFER, &previous_copy);
    gl::bind_vertex_array(foreign_vao);
    glGetIntegerv(GL_ELEMENT_ARRAY_BUFFER_BINDING, &attached);
    const GLenum attachment_error = glGetError();
    char attachment_detail[96];
    std::snprintf(attachment_detail, sizeof(attachment_detail), "VAO=%u EBO=%d expected=%u gl=0x%x",
                  unsigned(foreign_vao), attached, unsigned(foreign_buffers[1]), unsigned(attachment_error));
    receipt("foreign VAO kept its EBO", foreign_vao && attached == GLint(foreign_buffers[1]) &&
            attachment_error == GL_NO_ERROR, attachment_detail);
    gl::bind_vertex_array(previous_vao);
    const auto size = reinterpret_cast<PFNGLGETBUFFERPARAMETERIVPROC>(SDL_GL_GetProcAddress("glGetBufferParameteriv"));
    const auto read = reinterpret_cast<PFNGLGETBUFFERSUBDATAPROC>(SDL_GL_GetProcAddress("glGetBufferSubData"));
    for (int i = 0; i < 2; ++i) {
        GLint bytes = -1;
        std::array<GLuint, 4> got{};
        gl::bind_buffer(GL_COPY_READ_BUFFER, foreign_buffers[i]);
        if (size) size(GL_COPY_READ_BUFFER, GL_BUFFER_SIZE, &bytes);
        if (read && bytes == GLint(sizeof(got))) read(GL_COPY_READ_BUFFER, 0, sizeof(got), got.data());
        const GLenum err = glGetError();
        char detail[96];
        std::snprintf(detail, sizeof(detail), "buffer=%u bytes=%d sentinel match=%d gl=0x%x",
                      unsigned(foreign_buffers[i]), bytes, int(got == sentinel), unsigned(err));
        receipt(i == 0 ? "foreign VBO sentinel intact" : "foreign EBO sentinel intact",
                foreign_buffers[i] && bytes == GLint(sizeof(got)) && got == sentinel && err == GL_NO_ERROR, detail);
    }
    gl::bind_buffer(GL_COPY_READ_BUFFER, previous_copy);
    gl::delete_vertex_arrays(1, &foreign_vao);
    gl::delete_buffers(2, foreign_buffers);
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

// The two quads can be submitted together or separately. Inspect the linked
// program here, before the renderer returns the borrowed texture units.
template<class T> T texture_proc(const char* name) {
    auto fn = reinterpret_cast<T>(SDL_GL_GetProcAddress(name));
    if (!fn) wag::log::terminate("draw-contract", "missing GL 3.3 entry", name);
    return fn;
}

PFNGLGETFRAMEBUFFERATTACHMENTPARAMETERIVPROC color_attachment;
gl::pfn_draw_elements original_draw;
GLint write_texture;
int inspected_indices;

void check_draw_inputs(GLenum mode, GLsizei count, GLenum type, const void* indices) {
    static const auto uniform = texture_proc<PFNGLGETACTIVEUNIFORMPROC>("glGetActiveUniform");
    static const auto value = texture_proc<PFNGLGETUNIFORMIVPROC>("glGetUniformiv");
    GLint output = 0, program = 0, active = 0, uniforms = 0, name_size = 0;
    color_attachment(GL_DRAW_FRAMEBUFFER, GL_COLOR_ATTACHMENT0, GL_FRAMEBUFFER_ATTACHMENT_OBJECT_NAME, &output);
    if (output != write_texture || output == 0) {
        receipt("feedback fixture target", false, "scene color attachment changed before draw");
        return;
    }
    glGetIntegerv(GL_CURRENT_PROGRAM, &program);
    glGetIntegerv(GL_ACTIVE_TEXTURE, &active);
    gl::get_program_iv(program, GL_ACTIVE_UNIFORMS, &uniforms);
    gl::get_program_iv(program, GL_ACTIVE_UNIFORM_MAX_LENGTH, &name_size);
    std::string name(name_size, '\0');
    int inputs = 0;
    bool feedback = false;
    for (GLint i = 0; i < uniforms; ++i) {
        GLint size = 0;
        GLenum kind = 0;
        uniform(program, i, name_size, nullptr, &size, &kind, name.data());
        if (kind != GL_SAMPLER_2D) continue;
        for (GLint j = 0; j < size; ++j) {
            std::string element(name.c_str());
            if (size > 1) element.replace(element.rfind("[0]"), 3, "[" + std::to_string(j) + "]");
            const GLint location = gl::get_uniform_location(program, element.c_str());
            GLint unit = -1, texture = 0;
            value(program, location, &unit);
            gl::active_texture(GL_TEXTURE0 + unit);
            glGetIntegerv(GL_TEXTURE_BINDING_2D, &texture);
            if (texture == write_texture) {
                const auto detail = element + " unit=" + std::to_string(unit) +
                                    " input=write texture " + std::to_string(texture);
                receipt("framebuffer feedback", false, detail.c_str());
                feedback = true;
            }
            ++inputs;
        }
    }
    gl::active_texture(active);
    if (inputs && !feedback && mode == GL_TRIANGLES) inspected_indices += count;
    if (!feedback) original_draw(mode, count, type, indices);
}

void check_texture_inputs(wag::engine& engine) {
    auto& r = engine.renderer();
    std::uint64_t red_image = 0, blue_image = 0;
    const auto gen = texture_proc<PFNGLGENSAMPLERSPROC>("glGenSamplers");
    const auto bind = texture_proc<PFNGLBINDSAMPLERPROC>("glBindSampler");
    const auto param = texture_proc<PFNGLSAMPLERPARAMETERIPROC>("glSamplerParameteri");
    const auto border = texture_proc<PFNGLSAMPLERPARAMETERFVPROC>("glSamplerParameterfv");
    const auto remove = texture_proc<PFNGLDELETESAMPLERSPROC>("glDeleteSamplers");
    color_attachment = texture_proc<PFNGLGETFRAMEBUFFERATTACHMENTPARAMETERIVPROC>("glGetFramebufferAttachmentParameteriv");
    if (!r.lookup_image_handle("red", red_image) || !r.lookup_image_handle("blue", blue_image)) {
        receipt("texture fixture", false, "missing red/blue fixture image");
        return;
    }
    const auto queue_pair = [&] {
        r.begin_frame(engine.viewport().get_transform(), engine.viewport().get_viewport(),
                      engine.window().get_frame_geometry());
        const wag::draw::source_rect edge{0, 0.5, 0, 0};
        r.draw_image(red_image, 0, 0, 20, 70, 20, 20);
        r.draw_image(blue_image, 0, 1, 60, 70, 20, 20, &edge);
    };

    queue_pair();
    GLuint samplers[2]{};
    gen(2, samplers);
    const GLfloat opaque_red[]{1, 0, 0, 1};
    param(samplers[0], GL_TEXTURE_MIN_FILTER, GL_LINEAR);
    param(samplers[0], GL_TEXTURE_MAG_FILTER, GL_LINEAR);
    param(samplers[0], GL_TEXTURE_WRAP_S, GL_CLAMP_TO_BORDER);
    border(samplers[0], GL_TEXTURE_BORDER_COLOR, opaque_red);
    param(samplers[1], GL_TEXTURE_MIN_FILTER, GL_NEAREST);
    param(samplers[1], GL_TEXTURE_MAG_FILTER, GL_NEAREST);
    bind(0, samplers[0]);
    bind(1, samplers[1]);
    r.end_frame();
    gl::active_texture(GL_TEXTURE1);
    GLint restored = 0;
    glGetIntegerv(GL_SAMPLER_BINDING, &restored);
    gl::active_texture(GL_TEXTURE0);
    GLint base = 0;
    glGetIntegerv(GL_SAMPLER_BINDING, &base);
    const GLenum sampler_error = glGetError();
    receipt("sprite sampler bindings restored", samplers[0] && samplers[1] && base == GLint(samplers[0]) &&
            restored == GLint(samplers[1]) && sampler_error == GL_NO_ERROR, "units 0 and 1 after scene submission");
    remove(2, samplers); // Release the test samplers before present samples the scene.
    r.present_frame();
    read_pixels({{"first sprite texture", 60, 240, red},
                 {"second sprite uses unit zero sampler", 140, 240, {128, 0, 128}, 1}});

    queue_pair();
    GLint kind = 0;
    color_attachment(GL_DRAW_FRAMEBUFFER, GL_COLOR_ATTACHMENT0, GL_FRAMEBUFFER_ATTACHMENT_OBJECT_TYPE, &kind);
    color_attachment(GL_DRAW_FRAMEBUFFER, GL_COLOR_ATTACHMENT0, GL_FRAMEBUFFER_ATTACHMENT_OBJECT_NAME, &write_texture);
    if (kind != GL_TEXTURE || write_texture <= 0) {
        receipt("feedback fixture target", false, "expected a nonzero scene texture");
        r.end_frame();
        r.present_frame();
        return;
    }
    GLint prior[2]{};
    for (int i = 0; i < 2; ++i) {
        gl::active_texture(GL_TEXTURE2 + i);
        glGetIntegerv(GL_TEXTURE_BINDING_2D, &prior[i]);
        glBindTexture(GL_TEXTURE_2D, write_texture);
    }
    gl::active_texture(GL_TEXTURE0);
    inspected_indices = 0;
    original_draw = gl::draw_elements;
    gl::draw_elements = check_draw_inputs;
    r.end_frame();
    gl::draw_elements = original_draw;
    for (int i = 0; i < 2; ++i) {
        gl::active_texture(GL_TEXTURE2 + i);
        GLint texture = 0;
        glGetIntegerv(GL_TEXTURE_BINDING_2D, &texture);
        if (texture != write_texture) receipt("foreign texture binding changed", false,
                                               ("unit=" + std::to_string(2+i)).c_str());
        glBindTexture(GL_TEXTURE_2D, prior[i]);
    }
    gl::active_texture(GL_TEXTURE0);
    const GLenum feedback_error = glGetError();
    receipt("sprite samplers exclude scene write texture", inspected_indices == 12 && feedback_error == GL_NO_ERROR,
            ("checked indices=" + std::to_string(inspected_indices) + " expected=12").c_str());
    r.present_frame();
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
    snapshot(r, {{"cold self_only member", 416, 272, cyan}, {"cold self_only nonmember", 384, 272, blue},
                 {"mask preserves script alpha over blue", 502, 272, {128,0,127}, 1},
                 {"mask preserves container alpha over blue", 522, 272, {128,0,127}, 1}});
    check_light_stats(r, "warm light fill recorded", 1, 1256);

    pipeline.run_one_frame(engine);
    snapshot(r, {{"different spaces member", 416, 304, cyan}, {"different spaces nonmember", 384, 304, blue},
                 {"no light at doubled x", 512, 304, blue},
                 {"rotated container mask tip", 438, 276, {255,255,0}},
                 {"rotated container mask exterior", 430, 256, black}});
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
                 {"sorted texture exposed strip", 388, 240, blue},
                 {"transparent container red blue red", 64, 320, {160,0,64}, 1},
                 {"sorted same texture container tint", 156, 320, {64,0,0}},
                 {"sorted same texture exposed strip", 176, 320, red},
                 {"container after earlier script", 236, 320, {0,0,64}},
                 {"tied script after container", 248, 320, blue},
                 {"mixed batch retains container prefix", 332, 320, {0,0,64}}}, 481);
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
    check_foreign_buffers(); // Observe before snapshot() does its own redraw and buffer uploads.
    snapshot(r, {{"segment initial mul", 60, 180, red}, {"segment add variant", 140, 180, {255,255,0}},
                 {"segment returned mul", 220, 180, red}, {"segment mul after custom", 320, 180, red},
                 {"custom wide left UV", 416, 400, cyan}, {"custom wide right UV", 448, 400, red},
                 {"custom narrow left params", 488, 400, {255,0,255}}, {"custom narrow right UV", 504, 400, green}}, 481);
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
    check_texture_inputs(engine);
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
    lua_pushcfunction(L, bind_foreign_buffers);
    lua_setglobal(L, "draw_contract_bind_foreign_buffers");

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
