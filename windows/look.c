/* Reads the windows of the programs in one Windows folder and prints what they show.
 *
 * agentd starts it next to an open .exe program. It prints one line of JSON
 * whenever something on those windows changes, and ends when no window is left,
 * so that it never keeps a closed program's Windows folder running.
 */
#define UNICODE
#define _UNICODE
#include <windows.h>
#include <commctrl.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define PAUSE 300      /* milliseconds between looks */
#define PATIENCE 200   /* milliseconds a busy program gets to answer */
#define EMPTY_LIMIT 20 /* looks without any window before this ends */
#define MAX_ITEMS 200  /* rows of one list that are read */
#define MAX_TEXT 400
#define MAX_MENU_DEPTH 4
#ifndef MN_GETHMENU
#define MN_GETHMENU 0x01E1
#endif

typedef struct {
    char *data;
    size_t length, size;
} Text;

static Text out, last;
static int written; /* controls in the current window */

static void add(Text *text, const char *data, size_t length) {
    if (text->length + length + 1 > text->size) {
        text->size = (text->length + length + 1) * 2;
        text->data = realloc(text->data, text->size);
        if (!text->data) exit(1);
    }
    memcpy(text->data + text->length, data, length);
    text->length += length;
    text->data[text->length] = 0;
}

static void addf(const char *format, ...) {
    char buffer[512];
    va_list arguments;
    va_start(arguments, format);
    int length = vsnprintf(buffer, sizeof buffer, format, arguments);
    va_end(arguments);
    if (length > 0) add(&out, buffer, min((size_t)length, sizeof buffer - 1));
}

static void add_string(const WCHAR *wide) {
    char utf8[MAX_TEXT * 4 + 4];
    int length = WideCharToMultiByte(CP_UTF8, 0, wide, -1, utf8, sizeof utf8, NULL, NULL);
    addf("\"");
    for (int i = 0; i < length - 1; i++) {
        unsigned char c = utf8[i];
        if (c == '"' || c == '\\') addf("\\%c", c);
        else if (c < 0x20 || c == 0x7f) addf("\\u%04x", c);
        else add(&out, (char *)&c, 1);
    }
    addf("\"");
}

/* "&Save\tCtrl+S" is shown as "Save". */
static void plain(WCHAR *label) {
    WCHAR *to = label;
    for (WCHAR *from = label; *from && *from != '\t'; from++) {
        if (*from == '&' && from[1]) from++;
        *to++ = *from;
    }
    *to = 0;
}

static BOOL ask(HWND window, UINT message, WPARAM w, LPARAM l, LRESULT *answer) {
    DWORD_PTR result = 0;
    if (!SendMessageTimeoutW(window, message, w, l, SMTO_ABORTIFHUNG, PATIENCE, &result)) return FALSE;
    *answer = (LRESULT)result;
    return TRUE;
}

static void control(const char *role, const WCHAR *name, const WCHAR *text, const char *states, RECT area) {
    addf("%s{\"role\":\"%s\",\"name\":", written++ ? "," : "", role);
    add_string(name);
    addf(",\"text\":");
    add_string(text);
    addf(",\"states\":[%s],\"area\":[%ld,%ld,%ld,%ld]}", states, area.left, area.top, area.right, area.bottom);
}

/* Memory inside the other program: list rows can only be asked for through it. */
typedef struct {
    HANDLE process;
    char *memory;
    BOOL narrow; /* a 32-bit program */
} Remote;

#define REMOTE_TEXT 1024 /* where the text buffer starts */

static BOOL remote_open(Remote *remote, HWND window) {
    DWORD pid = 0;
    GetWindowThreadProcessId(window, &pid);
    remote->process = OpenProcess(PROCESS_VM_OPERATION | PROCESS_VM_READ | PROCESS_VM_WRITE | PROCESS_QUERY_INFORMATION,
                                  FALSE, pid);
    if (!remote->process) return FALSE;
    remote->memory = VirtualAllocEx(remote->process, NULL, 4096, MEM_COMMIT | MEM_RESERVE, PAGE_READWRITE);
    if (!remote->memory) {
        CloseHandle(remote->process);
        return FALSE;
    }
    remote->narrow = FALSE;
    IsWow64Process(remote->process, &remote->narrow);
    return TRUE;
}

static void remote_close(Remote *remote) {
    VirtualFreeEx(remote->process, remote->memory, 0, MEM_RELEASE);
    CloseHandle(remote->process);
}

static BOOL remote_ask(Remote *remote, HWND window, UINT message, WPARAM w, void *data, size_t size, LRESULT *answer) {
    return WriteProcessMemory(remote->process, remote->memory, data, size, NULL) &&
           ask(window, message, w, (LPARAM)remote->memory, answer) &&
           ReadProcessMemory(remote->process, remote->memory, data, size, NULL);
}

static void remote_text(Remote *remote, WCHAR *text) {
    text[0] = 0;
    ReadProcessMemory(remote->process, remote->memory + REMOTE_TEXT, text, MAX_TEXT * sizeof(WCHAR), NULL);
    text[MAX_TEXT - 1] = 0;
}

/* The same structures as a 32-bit program lays them out. */
typedef struct { UINT mask; int item, sub; UINT state, state_mask; DWORD text; int max, image; DWORD param; int more[6]; } Row32;
typedef struct { UINT mask; DWORD item; UINT state, state_mask; DWORD text; int max, image, selected, children; DWORD param; } Branch32;
typedef struct { UINT mask; DWORD state, state_mask, text; int max, image; DWORD param; } Tab32;

static RECT on_screen(HWND window, RECT area) {
    MapWindowPoints(window, NULL, (POINT *)&area, 2);
    return area;
}

static void list_view(HWND window) {
    LRESULT count = 0, first = 0, page = 0, columns = 0, answer;
    Remote remote;
    HWND header = NULL;
    ask(window, LVM_GETITEMCOUNT, 0, 0, &count);
    ask(window, LVM_GETTOPINDEX, 0, 0, &first);
    ask(window, LVM_GETCOUNTPERPAGE, 0, 0, &page);
    if (ask(window, LVM_GETHEADER, 0, 0, &answer) && answer) {
        header = (HWND)answer;
        ask(header, HDM_GETITEMCOUNT, 0, 0, &columns);
    }
    if (!count || !remote_open(&remote, window)) return;
    /* Icon views do not scroll by rows, so there every row is looked at. */
    LONG view = GetWindowLongW(window, GWL_STYLE) & LVS_TYPEMASK;
    LRESULT end = view == LVS_REPORT || view == LVS_LIST ? min(count, first + page + 1) : count;
    for (LRESULT row = first; row < end && row < first + MAX_ITEMS; row++) {
        WCHAR all[MAX_TEXT] = L"", name[MAX_TEXT] = L"", text[MAX_TEXT];
        for (int column = 0; column < max(1, min(columns, 12)); column++) {
            if (remote.narrow) {
                Row32 item = {.mask = LVIF_TEXT, .sub = column, .max = MAX_TEXT};
                item.text = (DWORD)(ULONG_PTR)(remote.memory + REMOTE_TEXT);
                if (!remote_ask(&remote, window, LVM_GETITEMTEXTW, row, &item, sizeof item, &answer)) break;
            } else {
                LVITEMW item = {.iSubItem = column, .cchTextMax = MAX_TEXT};
                item.pszText = (WCHAR *)(remote.memory + REMOTE_TEXT);
                if (!remote_ask(&remote, window, LVM_GETITEMTEXTW, row, &item, sizeof item, &answer)) break;
            }
            remote_text(&remote, text);
            if (column == 0) wcscpy(name, text);
            else if (text[0] && wcslen(all) + wcslen(text) + 4 < MAX_TEXT) {
                if (all[0]) wcscat(all, L" | ");
                wcscat(all, text);
            }
        }
        RECT area = {LVIR_LABEL, 0, 0, 0};
        if (!remote_ask(&remote, window, LVM_GETITEMRECT, row, &area, sizeof area, &answer) || !answer) continue;
        LRESULT state = 0;
        ask(window, LVM_GETITEMSTATE, row, LVIS_SELECTED, &state);
        control("table row", name, all, state & LVIS_SELECTED ? "\"selected\"" : "", on_screen(window, area));
    }
    remote_close(&remote);
}

static void tree_view(HWND window) {
    LRESULT item = 0, answer;
    Remote remote;
    if (!ask(window, TVM_GETNEXTITEM, TVGN_FIRSTVISIBLE, 0, &item) || !item || !remote_open(&remote, window)) return;
    RECT inside;
    GetClientRect(window, &inside);
    for (int row = 0; item && row < MAX_ITEMS; row++) {
        WCHAR text[MAX_TEXT];
        UINT state;
        int children;
        if (remote.narrow) {
            Branch32 branch = {.mask = TVIF_TEXT | TVIF_STATE | TVIF_CHILDREN, .item = (DWORD)item, .max = MAX_TEXT,
                               .state_mask = TVIS_EXPANDED | TVIS_SELECTED};
            branch.text = (DWORD)(ULONG_PTR)(remote.memory + REMOTE_TEXT);
            if (!remote_ask(&remote, window, TVM_GETITEMW, 0, &branch, sizeof branch, &answer)) break;
            state = branch.state, children = branch.children;
        } else {
            TVITEMW branch = {.mask = TVIF_TEXT | TVIF_STATE | TVIF_CHILDREN, .hItem = (HTREEITEM)item,
                              .cchTextMax = MAX_TEXT, .stateMask = TVIS_EXPANDED | TVIS_SELECTED};
            branch.pszText = (WCHAR *)(remote.memory + REMOTE_TEXT);
            if (!remote_ask(&remote, window, TVM_GETITEMW, 0, &branch, sizeof branch, &answer)) break;
            state = branch.state, children = branch.cChildren;
        }
        remote_text(&remote, text);
        RECT area = {0};
        size_t handle = remote.narrow ? sizeof(DWORD) : sizeof(HTREEITEM);
        memcpy(&area, &item, handle); /* the question is the item's handle, written over the answer */
        if (!remote_ask(&remote, window, TVM_GETITEMRECT, TRUE, &area, sizeof area, &answer) || !answer) break;
        if (area.top >= inside.bottom) break;
        control("tree item", text, L"",
                state & TVIS_SELECTED ? "\"selected\"" : state & TVIS_EXPANDED && children ? "\"expanded\"" : "",
                on_screen(window, area));
        if (!ask(window, TVM_GETNEXTITEM, TVGN_NEXTVISIBLE, item, &item)) break;
    }
    remote_close(&remote);
}

static void tabs(HWND window) {
    LRESULT count = 0, selected = -1, answer;
    Remote remote;
    ask(window, TCM_GETITEMCOUNT, 0, 0, &count);
    ask(window, TCM_GETCURSEL, 0, 0, &selected);
    if (!count || !remote_open(&remote, window)) return;
    for (LRESULT tab = 0; tab < min(count, MAX_ITEMS); tab++) {
        WCHAR text[MAX_TEXT];
        if (remote.narrow) {
            Tab32 item = {.mask = TCIF_TEXT, .max = MAX_TEXT};
            item.text = (DWORD)(ULONG_PTR)(remote.memory + REMOTE_TEXT);
            if (!remote_ask(&remote, window, TCM_GETITEMW, tab, &item, sizeof item, &answer)) break;
        } else {
            TCITEMW item = {.mask = TCIF_TEXT, .cchTextMax = MAX_TEXT};
            item.pszText = (WCHAR *)(remote.memory + REMOTE_TEXT);
            if (!remote_ask(&remote, window, TCM_GETITEMW, tab, &item, sizeof item, &answer)) break;
        }
        remote_text(&remote, text);
        RECT area = {0};
        remote_ask(&remote, window, TCM_GETITEMRECT, tab, &area, sizeof area, &answer);
        control("page tab", text, L"", tab == selected ? "\"selected\"" : "", on_screen(window, area));
    }
    remote_close(&remote);
}

static void status_bar(HWND window) {
    LRESULT count = 0, answer;
    Remote remote;
    ask(window, SB_GETPARTS, 0, 0, &count);
    if (!count || !remote_open(&remote, window)) return;
    for (LRESULT part = 0; part < min(count, 32); part++) {
        WCHAR text[MAX_TEXT];
        if (!ask(window, SB_GETTEXTLENGTHW, part, 0, &answer) || !LOWORD(answer) || LOWORD(answer) >= MAX_TEXT) continue;
        if (!ask(window, SB_GETTEXTW, part, (LPARAM)(remote.memory + REMOTE_TEXT), &answer)) break;
        remote_text(&remote, text);
        RECT area = {0};
        remote_ask(&remote, window, SB_GETRECT, part, &area, sizeof area, &answer);
        control("status bar", text, L"", "", on_screen(window, area));
    }
    remote_close(&remote);
}

static void list_box(HWND window) {
    LRESULT count = 0, first = 0, length, answer;
    RECT inside;
    GetClientRect(window, &inside);
    ask(window, LB_GETCOUNT, 0, 0, &count);
    ask(window, LB_GETTOPINDEX, 0, 0, &first);
    for (LRESULT row = first; row < count && row < first + MAX_ITEMS; row++) {
        WCHAR text[MAX_TEXT] = L"";
        RECT area = {0};
        if (!ask(window, LB_GETITEMRECT, row, (LPARAM)&area, &answer) || area.top >= inside.bottom) break;
        if (!ask(window, LB_GETTEXTLEN, row, 0, &length) || length >= MAX_TEXT || length < 0) continue;
        if (!ask(window, LB_GETTEXT, row, (LPARAM)text, &answer)) break;
        LRESULT selected = 0;
        ask(window, LB_GETSEL, row, 0, &selected);
        control("list item", text, L"", selected > 0 ? "\"selected\"" : "", on_screen(window, area));
    }
}

static void menu_items(HWND window, HMENU menu, int depth) {
    int count = GetMenuItemCount(menu);
    for (int i = 0; i < min(count, MAX_ITEMS) && depth < MAX_MENU_DEPTH; i++) {
        WCHAR name[MAX_TEXT] = L"";
        MENUITEMINFOW item = {.cbSize = sizeof item, .fMask = MIIM_STRING | MIIM_STATE | MIIM_FTYPE,
                              .dwTypeData = name, .cch = MAX_TEXT};
        RECT area = {0};
        if (!GetMenuItemInfoW(menu, i, TRUE, &item) || item.fType & MFT_SEPARATOR || !name[0]) continue;
        GetMenuItemRect(window, menu, i, &area);
        plain(name);
        control("menu item", name, L"",
                item.fState & MFS_DISABLED ? "\"disabled\"" : item.fState & MFS_CHECKED ? "\"checked\"" : "", area);
    }
}

static BOOL CALLBACK child(HWND window, LPARAM focus) {
    WCHAR class[128] = L"", text[MAX_TEXT] = L"";
    char states[128] = "";
    LRESULT answer = 0;
    RECT area;
    if (!IsWindowVisible(window) || !GetWindowRect(window, &area)) return TRUE;
    GetClassNameW(window, class, 128);
    /* Programs built with Windows Forms call these WindowsForms10.BUTTON.app.0 and so on. */
    if (!wcsncmp(class, L"WindowsForms10.", 15)) {
        memmove(class, class + 15, (wcslen(class + 15) + 1) * sizeof(WCHAR));
        WCHAR *end = wcschr(class, '.');
        if (end) *end = 0;
    }
    LONG style = GetWindowLongW(window, GWL_STYLE);
    BOOL secret = !wcsicmp(class, L"Edit") && style & ES_PASSWORD;
    if (!secret) ask(window, WM_GETTEXT, MAX_TEXT, (LPARAM)text, &answer);
    text[MAX_TEXT - 1] = 0;
    if (!IsWindowEnabled(window)) strcat(states, "\"disabled\"");
    if ((LPARAM)window == focus) strcat(states, states[0] ? ",\"focused\"" : "\"focused\"");

    if (!wcsicmp(class, L"Button")) {
        LONG kind = style & BS_TYPEMASK;
        const char *role = "push button";
        if (kind == BS_GROUPBOX) role = "grouping";
        else if (kind == BS_CHECKBOX || kind == BS_AUTOCHECKBOX || kind == BS_3STATE || kind == BS_AUTO3STATE) role = "check box";
        else if (kind == BS_RADIOBUTTON || kind == BS_AUTORADIOBUTTON) role = "radio button";
        if (ask(window, BM_GETCHECK, 0, 0, &answer) && answer == BST_CHECKED)
            strcat(states, states[0] ? ",\"checked\"" : "\"checked\"");
        plain(text);
        control(role, text, L"", states, area);
    } else if (!wcsicmp(class, L"Edit") || !wcsnicmp(class, L"RichEdit", 8) || !wcsnicmp(class, L"Scintilla", 9)) {
        if (!(style & ES_READONLY)) strcat(states, states[0] ? ",\"editable\"" : "\"editable\"");
        control(secret ? "password text" : "text", L"", text, states, area);
    } else if (!wcsicmp(class, L"ComboBox")) {
        control("combo box", text, L"", states, area);
    } else if (!wcsicmp(class, L"ListBox") || !wcsicmp(class, L"ComboLBox")) {
        list_box(window);
    } else if (!wcsicmp(class, L"SysListView32")) {
        list_view(window);
    } else if (!wcsicmp(class, L"SysTreeView32")) {
        tree_view(window);
    } else if (!wcsicmp(class, L"SysTabControl32")) {
        tabs(window);
    } else if (!wcsicmp(class, L"msctls_statusbar32")) {
        status_bar(window);
    } else if (!wcsicmp(class, L"msctls_progress32")) {
        WCHAR value[32] = L"";
        LRESULT position = 0, low = 0, high = 0;
        ask(window, PBM_GETPOS, 0, 0, &position);
        ask(window, PBM_GETRANGE, TRUE, 0, &low);
        ask(window, PBM_GETRANGE, FALSE, 0, &high);
        if (high > low) swprintf(value, 32, L"%d%%", (int)((position - low) * 100 / (high - low)));
        control("progress bar", value, L"", states, area);
    } else if (text[0]) {
        if (!wcsicmp(class, L"Static")) plain(text);
        control(!wcsicmp(class, L"Static") ? "label" : "panel", text, L"", states, area);
    }
    return TRUE;
}

static BOOL CALLBACK top(HWND window, LPARAM count) {
    WCHAR title[MAX_TEXT] = L"", class[128] = L"";
    LRESULT menu = 0;
    DWORD pid = 0, thread = GetWindowThreadProcessId(window, &pid);
    RECT area, frame;
    if (!IsWindowVisible(window) || IsIconic(window) || pid == GetCurrentProcessId()) return TRUE;
    GetClassNameW(window, class, 128);
    if (!wcscmp(class, L"#32769") || !wcscmp(class, L"Progman") || !wcscmp(class, L"Shell_TrayWnd")) return TRUE;
    if (!GetWindowRect(window, &frame) || IsRectEmpty(&frame) || !GetClientRect(window, &area)) return TRUE;
    area = on_screen(window, area);
    GetWindowTextW(window, title, MAX_TEXT);
    BOOL popup = !wcscmp(class, L"#32768");
    addf("%s{\"id\":%llu,\"menu\":%s,\"hung\":%s,\"title\":", (*(int *)count)++ ? "," : "",
         (unsigned long long)(ULONG_PTR)window, popup ? "true" : "false", IsHungAppWindow(window) ? "true" : "false");
    add_string(title);
    addf(",\"area\":[%ld,%ld,%ld,%ld],\"controls\":[", area.left, area.top, area.right, area.bottom);
    written = 0;
    if (popup) {
        if (ask(window, MN_GETHMENU, 0, 0, &menu) && menu) menu_items(NULL, (HMENU)menu, 0);
    } else {
        GUITHREADINFO focus = {.cbSize = sizeof focus};
        GetGUIThreadInfo(thread, &focus);
        if (GetMenu(window)) menu_items(window, GetMenu(window), 0);
        EnumChildWindows(window, child, (LPARAM)focus.hwndFocus);
    }
    addf("]}");
    return TRUE;
}

int main(void) {
    SetProcessDPIAware();
    for (int empty = 0; empty < EMPTY_LIMIT; Sleep(PAUSE)) {
        int count = 0;
        out.length = 0;
        addf("{\"windows\":[");
        EnumWindows(top, (LPARAM)&count);
        addf("]}\n");
        empty = count ? 0 : empty + 1;
        if (out.length != last.length || memcmp(out.data, last.data, out.length)) {
            if (fwrite(out.data, 1, out.length, stdout) != out.length || fflush(stdout)) return 0;
            last.length = 0;
            add(&last, out.data, out.length);
        }
    }
    return 0;
}
