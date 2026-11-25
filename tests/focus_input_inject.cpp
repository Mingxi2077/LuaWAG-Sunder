#include <SDL3/SDL.h>

extern "C" {
#include <lua.h>
#include <lauxlib.h>
}

namespace {

constexpr Sint32 focus_probe = 0x574147;

bool SDLCALL keep_probe_focus(void*, SDL_Event* event) {
    if (event->type == SDL_EVENT_WINDOW_FOCUS_GAINED ||
        event->type == SDL_EVENT_WINDOW_FOCUS_LOST) {
        return event->window.data1 == focus_probe;
    }
    return true;
}

void push_event(lua_State* L, SDL_Event& event) {
    SDL_ClearError();
    if (!SDL_PushEvent(&event)) {
        luaL_error(L, "SDL_PushEvent rejected event %u: %s",
                   static_cast<unsigned>(event.type), SDL_GetError());
    }
}

int queue_batch(lua_State* L) {
    const auto scancode = static_cast<SDL_Scancode>(luaL_checkinteger(L, 1));
    const auto wheel_y = static_cast<float>(luaL_checknumber(L, 2));
    int count = 0;
    SDL_Window** windows = SDL_GetWindows(&count);
    if (windows == nullptr) {
        return luaL_error(L, "SDL_GetWindows failed: %s", SDL_GetError());
    }
    if (count != 1) {
        SDL_free(windows);
        return luaL_error(L, "Expected one SDL window, found %d", count);
    }
    const SDL_WindowID window = SDL_GetWindowID(windows[0]);
    SDL_free(windows);

    SDL_Event event;
    if (!lua_isnoneornil(L, 3)) {
        SDL_zero(event);
        event.window.type = lua_toboolean(L, 3) ? SDL_EVENT_WINDOW_FOCUS_GAINED
                                               : SDL_EVENT_WINDOW_FOCUS_LOST;
        event.window.windowID = window;
        event.window.data1 = focus_probe;
        push_event(L, event);
    }

    SDL_zero(event);
    event.key.type = SDL_EVENT_KEY_DOWN;
    event.key.windowID = window;
    event.key.scancode = scancode;
    event.key.key = SDL_GetKeyFromScancode(scancode, SDL_KMOD_NONE, false);
    event.key.down = true;
    event.key.repeat = false;
    push_event(L, event);

    SDL_zero(event);
    event.wheel.type = SDL_EVENT_MOUSE_WHEEL;
    event.wheel.windowID = window;
    event.wheel.y = wheel_y;
    event.wheel.direction = SDL_MOUSEWHEEL_NORMAL;
    push_event(L, event);
    return 0;
}

int clear_filter(lua_State*) {
    SDL_SetEventFilter(nullptr, nullptr);
    return 0;
}

} // namespace

extern "C" __declspec(dllexport) int luaopen_focus_input_inject(lua_State* L) {
    SDL_SetEventFilter(keep_probe_focus, nullptr);
    lua_pushcfunction(L, queue_batch);
    lua_pushcfunction(L, clear_filter);
    return 2;
}
