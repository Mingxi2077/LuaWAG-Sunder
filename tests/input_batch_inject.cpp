#include <SDL3/SDL.h>
#include <SDL3/SDL_opengl.h>
#include <windows.h>

extern "C" {
#include <lua.h>
#include <lauxlib.h>
}

namespace {

void isolate_input() {
    constexpr Uint32 physical_events[] = {
        SDL_EVENT_KEY_DOWN, SDL_EVENT_KEY_UP,
        SDL_EVENT_MOUSE_MOTION, SDL_EVENT_MOUSE_BUTTON_DOWN,
        SDL_EVENT_MOUSE_BUTTON_UP, SDL_EVENT_MOUSE_WHEEL,
        SDL_EVENT_GAMEPAD_ADDED, SDL_EVENT_GAMEPAD_REMOVED,
        SDL_EVENT_GAMEPAD_BUTTON_DOWN, SDL_EVENT_GAMEPAD_BUTTON_UP,
        SDL_EVENT_GAMEPAD_AXIS_MOTION,
        SDL_EVENT_WINDOW_FOCUS_GAINED, SDL_EVENT_WINDOW_FOCUS_LOST,
    };
    for (const Uint32 type : physical_events) {
        SDL_SetEventEnabled(type, false);
    }
}

SDL_Window* only_window(lua_State* L) {
    int count = 0;
    SDL_Window** windows = SDL_GetWindows(&count);
    if (windows == nullptr) {
        luaL_error(L, "SDL_GetWindows failed: %s", SDL_GetError());
    }
    if (count != 1) {
        SDL_free(windows);
        luaL_error(L, "Expected one SDL window, found %d", count);
    }
    SDL_Window* const target = windows[0];
    SDL_free(windows);
    return target;
}

int queue_batch(lua_State* L) {
    const int step = static_cast<int>(luaL_checkinteger(L, 1));
    if (step < 1 || step > 3) {
        return luaL_error(L, "Expected input batch 1, 2 or 3");
    }
    SDL_Window* const target = only_window(L);
    const SDL_WindowID window = SDL_GetWindowID(target);

    auto push = [L](SDL_Event& event) {
        // Add only the fixture events to the same queue the engine polls.
        const int added = SDL_PeepEvents(&event, 1, SDL_ADDEVENT, 0, 0);
        if (added != 1) {
            luaL_error(L, "SDL_PeepEvents added %d for event %u: %s",
                       added, static_cast<unsigned>(event.type), SDL_GetError());
        }
    };
    auto key = [&](SDL_Scancode scancode, bool down, bool repeat = false) {
        SDL_Event event{};
        event.key.type = down ? SDL_EVENT_KEY_DOWN : SDL_EVENT_KEY_UP;
        event.key.windowID = window;
        event.key.scancode = scancode;
        event.key.key = SDL_GetKeyFromScancode(scancode, SDL_KMOD_NONE, false);
        event.key.down = down;
        event.key.repeat = repeat;
        push(event);
    };
    auto mouse = [&](bool down, float x, float y) {
        SDL_Event event{};
        event.button.type = down ? SDL_EVENT_MOUSE_BUTTON_DOWN : SDL_EVENT_MOUSE_BUTTON_UP;
        event.button.windowID = window;
        event.button.button = SDL_BUTTON_X2;
        event.button.down = down;
        event.button.x = x;
        event.button.y = y;
        push(event);
    };
    auto motion = [&](float x, float y) {
        SDL_Event event{};
        event.motion.type = SDL_EVENT_MOUSE_MOTION;
        event.motion.windowID = window;
        event.motion.x = x;
        event.motion.y = y;
        push(event);
    };
    auto wheel = [&](float y) {
        SDL_Event event{};
        event.wheel.type = SDL_EVENT_MOUSE_WHEEL;
        event.wheel.windowID = window;
        event.wheel.y = y;
        event.wheel.direction = SDL_MOUSEWHEEL_NORMAL;
        push(event);
    };

    if (step == 1) {
        int width, height, pw, ph;
        if (!SDL_GetWindowSize(target, &width, &height) || !SDL_GetWindowSizeInPixels(target, &pw, &ph)) {
            return luaL_error(L, "SDL window dimensions: %s", SDL_GetError());
        }
        if (width != 640 || height != 480 || pw != width || ph != height) {
            return luaL_error(L, "Fixture needs a 640x480 1:1 client; SDL window=%dx%d pixels=%dx%d",
                              width, height, pw, ph);
        }
        const float w = static_cast<float>(width);
        const float h = static_cast<float>(height);
        key(SDL_SCANCODE_F21, false);
        key(SDL_SCANCODE_F20, true);
        key(SDL_SCANCODE_F20, false);
        key(SDL_SCANCODE_F21, true);
        key(SDL_SCANCODE_F22, true, true);
        mouse(true, w / 8.0f, h / 4.0f);
        motion(w / 2.0f, h * 3.0f / 8.0f);
        mouse(false, w * 3.0f / 4.0f, h * 7.0f / 8.0f);
        wheel(7.0f);
        wheel(11.0f);
    } else if (step == 2) {
        key(SDL_SCANCODE_F21, false);
        key(SDL_SCANCODE_F22, false);
        mouse(false, 0.0f, 0.0f);
    } else {
        mouse(true, 160.5f, 359.5f);
        motion(160.5f, 120.25f);
        mouse(false, 320.5f, 0.25f);
    }
    return 0;
}

void rect_field(lua_State* L, const char* key, const SDL_Rect& r) {
    lua_createtable(L, 0, 4);
    lua_pushinteger(L, r.x); lua_setfield(L, -2, "x");
    lua_pushinteger(L, r.y); lua_setfield(L, -2, "y");
    lua_pushinteger(L, r.w); lua_setfield(L, -2, "w");
    lua_pushinteger(L, r.h); lua_setfield(L, -2, "h");
    lua_setfield(L, -2, key);
}

int geometry(lua_State* L) {
    SDL_Window* win = only_window(L);
    if (lua_toboolean(L, 1) && !SDL_SyncWindow(win)) {
        return luaL_error(L, "SDL_SyncWindow: %s", SDL_GetError());
    }
    const SDL_DisplayID display = SDL_GetDisplayForWindow(win);
    SDL_Rect window{}, bounds{}, work{};
    int pw, ph;
    if (display == 0 || !SDL_GetWindowPosition(win, &window.x, &window.y) ||
        !SDL_GetWindowSize(win, &window.w, &window.h) || !SDL_GetWindowSizeInPixels(win, &pw, &ph) ||
        !SDL_GetDisplayBounds(display, &bounds) || !SDL_GetDisplayUsableBounds(display, &work)) {
        return luaL_error(L, "SDL geometry on the fixture window: %s", SDL_GetError());
    }
    const auto flags = SDL_GetWindowFlags(win);
    lua_createtable(L, 0, 10);
    rect_field(L, "window", window);
    rect_field(L, "bounds", bounds);
    rect_field(L, "work", work);
    lua_pushinteger(L, display); lua_setfield(L, -2, "display");
    lua_pushinteger(L, pw); lua_setfield(L, -2, "pw");
    lua_pushinteger(L, ph); lua_setfield(L, -2, "ph");
    lua_pushboolean(L, (flags & SDL_WINDOW_FULLSCREEN) != 0); lua_setfield(L, -2, "fullscreen");
    lua_pushboolean(L, SDL_GetWindowFullscreenMode(win) != nullptr); lua_setfield(L, -2, "exclusive");
    lua_pushboolean(L, (flags & SDL_WINDOW_BORDERLESS) == 0); lua_setfield(L, -2, "bordered");
    lua_pushboolean(L, (flags & SDL_WINDOW_MAXIMIZED) != 0); lua_setfield(L, -2, "maximized");
    return 1;
}

int crop_rgb(lua_State* L) {
    // load_from_snapshot leaves its new texture bound. Read the crop, not GL_FRONT after swap.
    const auto level = reinterpret_cast<decltype(&glGetTexLevelParameteriv)>(SDL_GL_GetProcAddress("glGetTexLevelParameteriv"));
    const auto read = reinterpret_cast<decltype(&glGetTexImage)>(SDL_GL_GetProcAddress("glGetTexImage"));
    const auto error = reinterpret_cast<decltype(&glGetError)>(SDL_GL_GetProcAddress("glGetError"));
    if (!level || !read || !error) return luaL_error(L, "Desktop GL texture readback unavailable");
    GLint w = 0, h = 0;
    level(GL_TEXTURE_2D, 0, GL_TEXTURE_WIDTH, &w);
    level(GL_TEXTURE_2D, 0, GL_TEXTURE_HEIGHT, &h);
    if (w != 1 || h != 1) return luaL_error(L, "Snapshot probe expects a bound 1x1 crop, got %dx%d", w, h);
    GLubyte rgba[4]{};
    read(GL_TEXTURE_2D, 0, GL_RGBA, GL_UNSIGNED_BYTE, rgba);
    const GLenum code = error();
    if (code != GL_NO_ERROR) return luaL_error(L, "Crop read GL error %d", static_cast<int>(code));
    for (int i = 0; i < 3; ++i) lua_pushinteger(L, rgba[i]);
    return 3;
}

int resize_client(lua_State* L) {
    SDL_Window* win = only_window(L);
    const int w = static_cast<int>(luaL_checkinteger(L, 1));
    const int h = static_cast<int>(luaL_checkinteger(L, 2));
    if (SDL_GetWindowFlags(win) & SDL_WINDOW_FULLSCREEN) return luaL_error(L, "Expected a windowed client");
    if (!SDL_SetWindowSize(win, w, h) || !SDL_SyncWindow(win)) {
        return luaL_error(L, "SDL resize of fixture client: %s", SDL_GetError());
    }
    return 0;
}

int sleep_test_client(lua_State* L) {
    SDL_Window* const win = only_window(L);
    const bool restore = lua_toboolean(L, 1);
    const int w = 640; // Windows may enforce a minimum width; zero height is sufficient.
    const int h = restore ? 480 : 0;
    if (!SDL_IsMainThread()) return luaL_error(L, "Sleep probe must run on the SDL main thread");
    if (SDL_GetWindowFlags(win) & SDL_WINDOW_FULLSCREEN) return luaL_error(L, "Sleep probe requires a windowed client");
    const auto hwnd = static_cast<HWND>(SDL_GetPointerProperty(
        SDL_GetWindowProperties(win), SDL_PROP_WINDOW_WIN32_HWND_POINTER, nullptr));
    if (!hwnd) return luaL_error(L, "Sleep probe: SDL window has no HWND");
    SetLastError(0);
    const LONG style = GetWindowLongW(hwnd, GWL_STYLE);
    if (!style && GetLastError()) return luaL_error(L, "GetWindowLong(style): %d", static_cast<int>(GetLastError()));
    SetLastError(0);
    const LONG exstyle = GetWindowLongW(hwnd, GWL_EXSTYLE);
    if (!exstyle && GetLastError()) return luaL_error(L, "GetWindowLong(exstyle): %d", static_cast<int>(GetLastError()));
    RECT rect{0, 0, w, h};
    if (!AdjustWindowRectEx(&rect, static_cast<DWORD>(style), GetMenu(hwnd) != nullptr,
                            static_cast<DWORD>(exstyle)) ||
        !SetWindowPos(hwnd, nullptr, 0, 0, rect.right - rect.left, rect.bottom - rect.top,
                      SWP_NOMOVE | SWP_NOZORDER | SWP_NOACTIVATE)) {
        return luaL_error(L, "Sleep probe client resize: Win32 error %d", static_cast<int>(GetLastError()));
    }
    SDL_PumpEvents();
    int actual_w, actual_h;
    if (!SDL_GetWindowSize(win, &actual_w, &actual_h)) return luaL_error(L, "Sleep probe SDL size: %s", SDL_GetError());
    if (!GetClientRect(hwnd, &rect)) return luaL_error(L, "GetClientRect: %d", static_cast<int>(GetLastError()));
    if (actual_w != w || actual_h != h || rect.right != w || rect.bottom != h) {
        return luaL_error(L, "Sleep fixture blocked: requested client %dx%d, SDL=%dx%d, Win32=%dx%d; real zero client required, minimization is not sleep",
                          w, h, actual_w, actual_h, static_cast<int>(rect.right), static_cast<int>(rect.bottom));
    }
    return 0;
}

} // namespace

extern "C" __declspec(dllexport) int luaopen_input_batch_inject(lua_State* L) {
    isolate_input();
    lua_pushcfunction(L, queue_batch);
    return 1;
}

extern "C" __declspec(dllexport) int luaopen_display_contract_probe(lua_State* L) {
    lua_pushcfunction(L, geometry);
    lua_pushcfunction(L, crop_rgb);
    lua_pushcfunction(L, resize_client);
    return 3;
}

extern "C" __declspec(dllexport) int luaopen_reload_sleep_probe(lua_State* L) {
    lua_pushcfunction(L, geometry);
    lua_pushcfunction(L, crop_rgb);
    lua_pushcfunction(L, sleep_test_client);
    return 3;
}
