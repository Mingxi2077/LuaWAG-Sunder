#pragma once

#include <cstddef>
#include <SDL3/SDL.h>
#include <SDL3/SDL_opengl.h>

extern "C" {
#include <lua.h>
#include <lauxlib.h>
}

inline int crop_rgb(lua_State* L) {
    // load_from_snapshot leaves the newly cropped texture bound.
    const auto level = reinterpret_cast<decltype(&glGetTexLevelParameteriv)>(SDL_GL_GetProcAddress("glGetTexLevelParameteriv"));
    const auto read = reinterpret_cast<decltype(&glGetTexImage)>(SDL_GL_GetProcAddress("glGetTexImage"));
    const auto error = reinterpret_cast<decltype(&glGetError)>(SDL_GL_GetProcAddress("glGetError"));
    if (!level || !read || !error) return luaL_error(L, "Desktop GL texture readback unavailable");
    GLint w = 0, h = 0;
    level(GL_TEXTURE_2D, 0, GL_TEXTURE_WIDTH, &w);
    level(GL_TEXTURE_2D, 0, GL_TEXTURE_HEIGHT, &h);
    const int expected_w = luaL_optint(L, 1, 1);
    const int expected_h = luaL_optint(L, 2, 1);
    if (w <= 0 || h <= 0 || w != expected_w || h != expected_h)
        return luaL_error(L, "Expected a bound %dx%d crop, got %dx%d", expected_w, expected_h, w, h);
    const auto width = static_cast<std::size_t>(w);
    auto* rgba = static_cast<GLubyte*>(lua_newuserdata(L, width * static_cast<std::size_t>(h) * 4));
    read(GL_TEXTURE_2D, 0, GL_RGBA, GL_UNSIGNED_BYTE, rgba);
    const GLenum code = error();
    if (code != GL_NO_ERROR) return luaL_error(L, "Crop read GL error %d", static_cast<int>(code));
    const auto center = (static_cast<std::size_t>(h / 2) * width + width / 2) * 4;
    for (int i = 0; i < 3; ++i) lua_pushinteger(L, rgba[center + i]);
    return 3;
}
