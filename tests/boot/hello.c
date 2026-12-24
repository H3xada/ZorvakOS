/* A Windows program with a window: writes a file, so the test knows it ran, and shows a message. */
#include <stdio.h>
#include <windows.h>

int WINAPI WinMain(HINSTANCE instance, HINSTANCE previous, LPSTR arguments, int show) {
    FILE *file = fopen("C:\\zorvak.txt", "w");
    if (!file) return 1;
    fputs("ran", file);
    fclose(file);
    MessageBoxA(NULL, "This is a Windows program.", "Hello from ZorvakOS", MB_OK);
    return 0;
}
