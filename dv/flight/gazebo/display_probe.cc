// Probe the same X display and GLX implementation as the Ogre 2 GUI.
#include <GL/gl.h>
#include <GL/glx.h>
#include <X11/Xlib.h>
#include <cstdio>

int main() {
    Display *display = XOpenDisplay(nullptr);
    if (!display) return 1;
    const int screen = DefaultScreen(display);
    int attributes[] = {GLX_RGBA, GLX_DOUBLEBUFFER, None};
    XVisualInfo *visual = glXChooseVisual(display, screen, attributes);
    if (!visual) return 2;
    Window root = RootWindow(display, screen);
    XSetWindowAttributes window_attributes{};
    window_attributes.colormap = XCreateColormap(display, root, visual->visual, AllocNone);
    auto window = XCreateWindow(display, root, 0, 0, 16, 16, 0, visual->depth, InputOutput,
                                visual->visual, CWColormap, &window_attributes);
    auto context = glXCreateContext(display, visual, nullptr, True);
    if (!context || !glXMakeCurrent(display, window, context)) return 3;
    std::printf("%s\n%s\n%d %d\n", glGetString(GL_RENDERER), glGetString(GL_VERSION),
                DisplayWidth(display, screen), DisplayHeight(display, screen));
    glXMakeCurrent(display, None, nullptr);
    glXDestroyContext(display, context);
    XDestroyWindow(display, window);
    XFreeColormap(display, window_attributes.colormap);
    XFree(visual);
    XCloseDisplay(display);
}
