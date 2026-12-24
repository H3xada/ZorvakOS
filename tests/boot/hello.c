/* A Windows program for the boot test. It writes a file, so the test knows it
 * ran, has a real button, and draws some text itself like a game does. */
#include <stdio.h>
#include <windows.h>

static LRESULT CALLBACK handle(HWND window, UINT message, WPARAM w, LPARAM l) {
    if (message == WM_PAINT) {
        PAINTSTRUCT paint;
        HDC context = BeginPaint(window, &paint);
        HFONT font = CreateFontA(40, 0, 0, 0, FW_BOLD, 0, 0, 0, 0, 0, 0, ANTIALIASED_QUALITY, 0, "Arial");
        SelectObject(context, font);
        TextOutA(context, 60, 120, "Level 7 loaded", 14);
        EndPaint(window, &paint);
        DeleteObject(font);
        return 0;
    }
    if (message == WM_COMMAND && LOWORD(w) == 1) {
        MessageBoxA(window, "Could not reach the server.", "Update failed", MB_OK | MB_ICONERROR);
        return 0;
    }
    if (message == WM_DESTROY) PostQuitMessage(0);
    return DefWindowProcA(window, message, w, l);
}

int WINAPI WinMain(HINSTANCE instance, HINSTANCE previous, LPSTR arguments, int show) {
    WNDCLASSA class = {.lpfnWndProc = handle, .hInstance = instance, .lpszClassName = "ZorvakTest",
                       .hbrBackground = (HBRUSH)(COLOR_WINDOW + 1)};
    MSG message;
    FILE *file = fopen("C:\\zorvak.txt", "w");
    if (!file) return 1;
    fputs("ran", file);
    fclose(file);
    RegisterClassA(&class);
    HWND window = CreateWindowA("ZorvakTest", "Hello from ZorvakOS", WS_OVERLAPPEDWINDOW | WS_VISIBLE, 100, 100, 600,
                                400, NULL, NULL, instance, NULL);
    CreateWindowA("BUTTON", "Update now", WS_CHILD | WS_VISIBLE, 60, 40, 160, 36, window, (HMENU)1, instance, NULL);
    while (GetMessageA(&message, NULL, 0, 0)) {
        TranslateMessage(&message);
        DispatchMessageA(&message);
    }
    return 0;
}
