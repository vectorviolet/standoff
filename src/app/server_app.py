"""Server GUI (Layer 3): a Tkinter window that drives a GameServer.

This is the only place that knows about tkinter. It owns no sockets and no game
rules — it starts/stops a GameServer, shows its status log, and lets an operator
broadcast a raw command. All transport and lobby logic lives below it in
net.game_server / net.transport / net.protocol.
"""

from __future__ import annotations

import sys
import threading
from typing import Any
from datetime import datetime
from pathlib import Path
from tkinter import Tk, Label, Text, Button, Frame, Entry, END

from util.constants import SERVER_TITLE, SERVER_SIZE, SERVER_ADDR
from net.game_server import GameServer

FONT_NAME = "Comic Sans MS"

# Window-chrome helpers (borderless drag + taskbar registration). windll is
# Windows-only (ctypes has no such attribute on Linux/macOS) -- imported
# lazily, only on win32, so the module itself still imports everywhere; the
# taskbar-registration workaround below is skipped on other platforms
# instead. The constants mirror Win32 API names (hence the spell-check
# suppressions), and the user32 functions are resolved dynamically by
# ctypes, so static analyzers can't see them -- those are false positives,
# not missing references.
if sys.platform == "win32":
    from ctypes import windll
else:
    windll: Any = None  # only used on Windows (see set_app_window callers)

# noinspection SpellCheckingInspection
GWL_EXSTYLE = -20
# noinspection SpellCheckingInspection
WS_EX_APPWINDOW = 0x00040000
WS_EX_TOOLWINDOW = 0x00000080


# noinspection PyUnresolvedReferences,SpellCheckingInspection
def set_app_window(root) -> None:
    hwnd = windll.user32.GetParent(root.winfo_id())
    style = windll.user32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
    style = style & ~WS_EX_TOOLWINDOW
    style = style | WS_EX_APPWINDOW
    windll.user32.SetWindowLongPtrW(hwnd, GWL_EXSTYLE, style)
    # re-assert the new window style
    root.withdraw()
    root.after(10, root.deiconify)


class Grip:
    """Makes a window draggable."""

    def __init__(self, parent, disable=None, releasecmd=None) -> None:
        self.parent = parent
        self.root = parent.winfo_toplevel()

        self.disable = disable

        if isinstance(disable, str):
            self.disable = disable.lower()

        self.release_cmd = releasecmd

        # Drag state, filled in on press (relative_position) and read while moving.
        self.ori_x = self.ori_y = 0
        self.rel_x = self.rel_y = 0

        self.parent.bind("<Button-1>", self.relative_position)
        self.parent.bind("<ButtonRelease-1>", self.drag_unbind)

    def relative_position(self, _event) -> None:
        cx, cy = self.parent.winfo_pointerxy()
        geo = self.root.geometry().split("+")
        self.ori_x, self.ori_y = int(geo[1]), int(geo[2])
        self.rel_x = cx - self.ori_x
        self.rel_y = cy - self.ori_y

        self.parent.bind("<Motion>", self.drag_wid)

    def drag_wid(self, _event) -> None:
        cx, cy = self.parent.winfo_pointerxy()
        d = self.disable
        x = cx - self.rel_x
        y = cy - self.rel_y

        if d == "x":
            x = self.ori_x

        elif d == "y":
            y = self.ori_y

        self.root.geometry("+%i+%i" % (x, y))

    def drag_unbind(self, _event) -> None:
        self.parent.unbind("<Motion>")

        if self.release_cmd is not None:
            self.release_cmd()


class Application(Tk):
    # Set by set_size() (called from __init__); declared here so they're not
    # flagged as defined outside __init__.
    width: int
    height: int

    def __init__(self) -> None:
        super().__init__()

        # Persist every log line to a timestamped file (one per run). print_log is
        # called from server threads, so the file write is guarded by a lock. The
        # Clear Log button wipes only the on-screen Text widget — the file keeps
        # the full history, so a past session or a pre-clear crash is never lost.
        self._log_lock = threading.Lock()
        logs_dir = Path("logs")
        logs_dir.mkdir(exist_ok=True)
        self._log_path = logs_dir / f"server-{datetime.now():%Y%m%d-%H%M%S}.log"
        self._log_file = open(self._log_path, "a", encoding="utf-8")

        # GUI is game-unaware beyond this: it hands the server a log callback and
        # then only calls serve()/close()/broadcast().
        self.server = GameServer(on_status=self.print_log)

        self.set_window_title(SERVER_TITLE)
        self.set_size(SERVER_SIZE)
        self.center_window()
        self.make_unresizable()
        self.make_borderless()
        self.show_in_task_bar()

        main_frame = Frame(bg="gray", width=self.width, height=self.height)
        main_frame.pack_propagate(False)
        main_frame.pack(fill="both", expand=True)

        top_frame = Frame(main_frame, bg="#505050")
        top_frame.place(x=0, y=0, anchor="nw", width=self.width, height=40)
        Grip(top_frame)

        Label(
            top_frame,
            bg="#505050",
            fg="white",
            font=(FONT_NAME, 15),
            text=SERVER_TITLE,
        ).pack()

        Button(top_frame, text="X", bg="#FF6666", fg="white", command=self.exit).place(
            x=self.width - 75, y=0, anchor="nw", width=75, height=40
        )

        Label(main_frame, text="Command Log", font=(FONT_NAME, 13)).place(
            x=20, y=60, anchor="nw"
        )

        self.command_log = Text(
            main_frame, bg="white", fg="green", font=(FONT_NAME, 12)
        )
        self.command_log.config(state="disabled")
        self.command_log.place(
            x=20, y=110, anchor="nw", width=self.width - 160, height=self.height - 250
        )

        self.start_button = Button(
            main_frame,
            bg="orange",
            fg="white",
            font=(FONT_NAME, 12),
            text="START",
            command=self.start_server,
        )
        self.start_button.place(
            x=self.width - 120, y=110, anchor="nw", width=100, height=50
        )

        self.restart_button = Button(
            main_frame,
            bg="orange",
            fg="white",
            font=(FONT_NAME, 12),
            text="RESTART",
            command=self.restart_server,
        )
        self.restart_button.place(
            x=self.width - 120, y=170, anchor="nw", width=100, height=50
        )

        self.close_button = Button(
            main_frame,
            bg="orange",
            fg="white",
            font=(FONT_NAME, 12),
            text="CLOSE",
            command=self.close_server,
        )
        self.close_button.place(
            x=self.width - 120, y=230, anchor="nw", width=100, height=50
        )

        # Clears the on-screen log only; the file log (self._log_file) is untouched.
        self.clear_log_button = Button(
            main_frame,
            bg="orange",
            fg="white",
            font=(FONT_NAME, 12),
            text="CLEAR LOG",
            command=self.clear_log,
        )
        self.clear_log_button.place(
            x=self.width - 120, y=290, anchor="nw", width=100, height=50
        )

        Label(main_frame, text="Command Entry", font=(FONT_NAME, 13)).place(
            x=20, y=self.height - 120, anchor="nw"
        )

        self.command_entry = Entry(main_frame)
        self.command_entry.place(
            x=20, y=self.height - 70, anchor="nw", width=self.width - 160, height=50
        )

        self.send_button = Button(
            main_frame,
            bg="orange",
            fg="white",
            font=(FONT_NAME, 12),
            text="SEND",
            command=self.send_command,
        )
        self.send_button.place(
            x=self.width - 120, y=self.height - 70, anchor="nw", width=100, height=50
        )

        self.start_button["state"] = "normal"
        self.restart_button["state"] = "disabled"
        self.close_button["state"] = "disabled"
        self.send_button["state"] = "disabled"

    def start(self) -> None:
        self.start_server()
        self.mainloop()

    def center_window(self) -> None:
        self.update_idletasks()
        width = self.winfo_width()
        frm_width = self.winfo_rootx() - self.winfo_x()
        win_width = width + 2 * frm_width
        height = self.winfo_height()
        titlebar_height = self.winfo_rooty() - self.winfo_y()
        win_height = height + titlebar_height + frm_width
        x = self.winfo_screenwidth() // 2 - win_width // 2
        y = self.winfo_screenheight() // 2 - win_height // 2
        self.geometry("{}x{}+{}+{}".format(width, height, x, y))
        self.deiconify()

    def show_in_task_bar(self) -> None:
        # set_app_window works around Windows hiding overrideredirect(True)
        # windows from the taskbar -- other window managers don't have that
        # problem, and windll doesn't exist to call it with off win32 anyway.
        if sys.platform == "win32":
            self.after(10, set_app_window, self)

    def set_window_title(self, text: str) -> None:
        self.wm_title(text)

    def set_size(self, size) -> None:
        self.width, self.height = size
        self.geometry(str(self.width) + "x" + str(self.height))

    def make_unresizable(self) -> None:
        self.resizable(False, False)

    def make_borderless(self) -> None:
        self.overrideredirect(True)

    def exit(self) -> None:
        self.close_server()
        with self._log_lock:
            self._log_file.close()
        self.destroy()

    def start_server(self) -> None:
        if not self.server.is_running:
            # serve() blocks in its accept loop, so run it off the GUI thread.
            threading.Thread(
                target=self.server.serve, args=(SERVER_ADDR,), daemon=True
            ).start()

            self.start_button["state"] = "disabled"
            self.restart_button["state"] = "normal"
            self.close_button["state"] = "normal"
            self.send_button["state"] = "normal"

    def send_command(self) -> None:
        text = self.command_entry.get()
        parts = text.split()

        if not parts:
            return

        command = parts[0]
        value = parts[1] if len(parts) > 1 else None
        self.server.broadcast(command, value)

    def restart_server(self) -> None:
        self.close_server()
        self.start_server()

    def close_server(self) -> None:
        self.server.close()

        self.start_button["state"] = "normal"
        self.restart_button["state"] = "disabled"
        self.close_button["state"] = "disabled"
        self.send_button["state"] = "disabled"

    def print_log(self, text) -> None:
        line = "[SERVER] => " + text
        # On-screen view (transient — Clear Log wipes this).
        self.command_log.config(state="normal")
        self.command_log.insert(END, line + "\n")
        self.command_log.config(state="disabled")
        self.command_log.yview(END)
        # Persistent file (survives Clear Log, restarts, and crashes).
        with self._log_lock:
            self._log_file.write(f"{datetime.now():%Y-%m-%d %H:%M:%S} {line}\n")
            self._log_file.flush()

    def clear_log(self) -> None:
        # Wipe only the on-screen log; the file log keeps the full history.
        self.command_log.config(state="normal")
        self.command_log.delete("1.0", END)
        self.command_log.config(state="disabled")


if __name__ == "__main__":
    Application().start()
