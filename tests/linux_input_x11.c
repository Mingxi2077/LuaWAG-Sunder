/* xdotool can use global XTEST even with --window when the target has focus.
 * Send the native X11 key event exclusively to the specified test client. */
#include <X11/Xlib.h>
#include <stdlib.h>
#include <string.h>

int main(int argc, char **argv) {
    if (argc != 4) return 2;
    Display *display = XOpenDisplay(NULL);
    if (!display) return 1;
    Window window = strtoul(argv[1], NULL, 10);
    if (!window) return 2;
    if (!strcmp(argv[2], "zero-height")) {
        XResizeWindow(display, window, (unsigned int)strtoul(argv[3], NULL, 10), 0);
        XSync(display, False);
        XCloseDisplay(display);
        return 0;
    }
    XEvent event = {0};
    event.xkey.display = display;
    event.xkey.window = window;
    event.xkey.root = DefaultRootWindow(display);
    event.xkey.same_screen = True;
    event.xkey.keycode = XKeysymToKeycode(display, XStringToKeysym(argv[3]));
    if (!event.xkey.keycode) return 2;
    int down = !strcmp(argv[2], "keydown") || !strcmp(argv[2], "key");
    int up = !strcmp(argv[2], "keyup") || !strcmp(argv[2], "key");
    if (!down && !up) return 2;
    if (down) {
        event.type = KeyPress;
        if (!XSendEvent(display, window, False, KeyPressMask, &event)) return 1;
    }
    if (up) {
        event.type = KeyRelease;
        if (!XSendEvent(display, window, False, KeyReleaseMask, &event)) return 1;
    }
    XSync(display, False);
    XCloseDisplay(display);
    return 0;
}
