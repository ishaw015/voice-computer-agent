"""Test window whose targets have NO accessible name: shapes drawn on a Tk canvas.
UI Automation sees only the window and an unnamed pane. Clicking a shape prints which one."""
import sys
import tkinter as tk

root = tk.Tk()
root.title(sys.argv[2] if len(sys.argv) > 2 else "No-name target test")
size = sys.argv[5] if len(sys.argv) > 5 else "520x320"  # optional: a bigger window, e.g. 1200x780
root.geometry(f"{size}+{sys.argv[3] if len(sys.argv) > 3 else 300}+{sys.argv[4] if len(sys.argv) > 4 else 200}")
cv = tk.Canvas(root, bg="white", highlightthickness=0)
cv.pack(fill="both", expand=True)
shapes = {
    "green circle": cv.create_oval(60, 100, 160, 200, fill="#00b894", outline=""),
    "orange square": cv.create_rectangle(210, 100, 310, 200, fill="#f47230", outline=""),
    "blue triangle": cv.create_polygon(410, 100, 360, 200, 460, 200, fill="#257de0", outline=""),
}
status = cv.create_text(260, 270, text="nothing clicked", font=("Segoe UI", 12))


def hit(name):
    def on(_e):
        cv.itemconfigure(status, text=f"clicked: {name}")
        print(f"CLICKED {name}", flush=True)
    return on


for n, item in shapes.items():
    cv.tag_bind(item, "<Button-1>", hit(n))
root.after(int(sys.argv[1]) * 1000 if len(sys.argv) > 1 else 120000, root.destroy)
root.lift(); root.attributes("-topmost", True); root.after(300, lambda: root.attributes("-topmost", False))
root.focus_force()
root.mainloop()
