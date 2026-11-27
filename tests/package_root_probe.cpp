#include "snapshot_crop.hpp"

#ifdef _WIN32
#define PROBE_EXPORT __declspec(dllexport)
#else
#define PROBE_EXPORT __attribute__((visibility("default")))
#endif

extern "C" PROBE_EXPORT int luaopen_package_root_probe(lua_State* L) {
    const char* driver = SDL_GetCurrentVideoDriver();
    const auto get = reinterpret_cast<decltype(&glGetIntegerv)>(SDL_GL_GetProcAddress("glGetIntegerv"));
    const auto string = reinterpret_cast<decltype(&glGetString)>(SDL_GL_GetProcAddress("glGetString"));
    if (!SDL_GL_GetCurrentContext() || !driver || !get || !string) {
        return luaL_error(L, "Cannot query current SDL video driver and desktop GL context");
    }

    GLint major = 0, minor = 0, profile = 0;
    get(GL_MAJOR_VERSION, &major);
    get(GL_MINOR_VERSION, &minor);
    get(GL_CONTEXT_PROFILE_MASK, &profile);
    lua_pushstring(L, driver);
    lua_pushinteger(L, major);
    lua_pushinteger(L, minor);
    lua_pushboolean(L, (profile & GL_CONTEXT_CORE_PROFILE_BIT) != 0);
    lua_pushcfunction(L, crop_rgb);
    const GLenum fields[] = {GL_VENDOR, GL_RENDERER, GL_VERSION};
    for (GLenum field : fields) {
        const auto* value = string(field);
        if (!value || !*value) return luaL_error(L, "Empty GL device/driver string for %d", int(field));
        lua_pushstring(L, reinterpret_cast<const char*>(value));
    }
    return 8;
}

static int output_geometry(lua_State* L) {
    SDL_Window* window = SDL_GL_GetCurrentWindow();
    int width = 0, height = 0;
    if (!window || !SDL_GetWindowSizeInPixels(window, &width, &height)) {
        return luaL_error(L, "Cannot query SDL output size: %s", SDL_GetError());
    }
    lua_createtable(L, 0, 2);
    lua_pushinteger(L, width);
    lua_setfield(L, -2, "pw");
    lua_pushinteger(L, height);
    lua_setfield(L, -2, "ph");
    return 1;
}

extern "C" PROBE_EXPORT int luaopen_display_contract_probe(lua_State* L) {
    lua_pushcfunction(L, output_geometry);
    lua_pushcfunction(L, crop_rgb);
    return 2;
}
