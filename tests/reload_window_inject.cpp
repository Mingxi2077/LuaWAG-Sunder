#include <SDL3/SDL.h>
#include <windows.h>
#include <commctrl.h>
#include <fstream>

extern "C" {
#include <lua.h>
#include <lauxlib.h>
}

namespace {

constexpr UINT drive_message = WM_APP + 0x172;
int pulse = -1; // Awaiting dispatch; 0 means the driver has returned.
char drive_error[256]{};

LRESULT CALLBACK drive(HWND window, UINT message, WPARAM wparam, LPARAM lparam,
                       UINT_PTR id, DWORD_PTR data) {
    if (message != drive_message) {
        return DefSubclassProc(window, message, wparam, lparam);
    }
    RemoveWindowSubclass(window, drive, id);

    // Do not let a normal frame consume A before the message is dispatched.
    std::ofstream command("debug/command.txt", std::ios::binary | std::ios::app);
    command << "reload scripts\n";
    command.close();
    if (!command) {
        SDL_strlcpy(drive_error, "Could not append A to debug/command.txt", sizeof(drive_error));
        return 0;
    }

    // The default 60 Hz clock is already armed. Both ticks are due while
    // this one dispatch still holds the normal main loop at the event pump.
    for (int step = 1; step <= 2; ++step) {
        SDL_Delay(40);
        pulse = step;
        SDL_Event event{};
        event.window.type = SDL_EVENT_WINDOW_MOVED;
        event.window.windowID = static_cast<SDL_WindowID>(data);
        if (!SDL_PushEvent(&event)) {
            SDL_snprintf(drive_error, sizeof(drive_error), "SDL_PushEvent at pulse %d: %s",
                         step, SDL_GetError());
            break;
        }
    }
    pulse = 0;
    return 0;
}

int arm(lua_State* L) {
    int count = 0;
    SDL_Window** windows = SDL_GetWindows(&count);
    if (windows == nullptr) {
        return luaL_error(L, "SDL_GetWindows: %s", SDL_GetError());
    }
    if (count != 1) {
        SDL_free(windows);
        return luaL_error(L, "Expected one SDL window, found %d", count);
    }
    const auto id = SDL_GetWindowID(windows[0]);
    const auto hwnd = static_cast<HWND>(SDL_GetPointerProperty(
        SDL_GetWindowProperties(windows[0]), SDL_PROP_WINDOW_WIN32_HWND_POINTER, nullptr));
    SDL_free(windows);
    if (hwnd == nullptr) {
        return luaL_error(L, "SDL window has no HWND");
    }

    // A regression could destroy Lua while drive() is still on the stack.
    HMODULE module = nullptr;
    if (!GetModuleHandleExW(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS | GET_MODULE_HANDLE_EX_FLAG_PIN,
                            reinterpret_cast<LPCWSTR>(&drive), &module)) {
        return luaL_error(L, "Pinning test module failed: %lu", GetLastError());
    }
    if (!SetWindowSubclass(hwnd, drive, 1, id)) {
        return luaL_error(L, "SetWindowSubclass failed");
    }
    if (!PostMessageW(hwnd, WM_ENTERSIZEMOVE, 0, 0) ||
        !PostMessageW(hwnd, drive_message, 0, 0) ||
        !PostMessageW(hwnd, WM_EXITSIZEMOVE, 0, 0)) {
        const auto error = GetLastError();
        RemoveWindowSubclass(hwnd, drive, 1);
        return luaL_error(L, "PostMessageW failed: %lu", error);
    }
    return 0;
}

int current_pulse(lua_State* L) {
    lua_pushinteger(L, pulse);
    lua_pushstring(L, drive_error);
    return 2;
}

} // namespace

extern "C" __declspec(dllexport) int luaopen_reload_window_inject(lua_State* L) {
    lua_pushcfunction(L, arm);
    lua_pushcfunction(L, current_pulse);
    return 2;
}
