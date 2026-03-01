from __future__ import annotations

import os
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Dict, List, Optional, Tuple

from hashing import find_duplicates

# Предпросмотр изображений (Pillow опционален)
try:
    from PIL import Image
    from PIL.ImageTk import PhotoImage as PILPhotoImage

    _HAS_PILLOW = True
except ImportError:
    _HAS_PILLOW = False

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp"}
PREVIEW_MIN_SIZE = 150


class HashGuiApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("Поиск дубликатов по хэшу")
        self.root.geometry("900x600")

        self.folder_var = tk.StringVar()
        self.recursive_var = tk.BooleanVar(value=True)
        self.algo_var = tk.StringVar(value="sha256")
        self.mode_var = tk.StringVar(value="content")  # "content" or "content_name"
        self.status_var = tk.StringVar(value="Готово")

        # hash -> list of paths (str)
        self.current_duplicates: Dict[str, List[str]] = {}
        # path (str) -> BooleanVar for checkbox
        self.file_vars: Dict[str, tk.BooleanVar] = {}

        self._scan_thread: threading.Thread | None = None
        self._preview_image_ref: Optional[tk.PhotoImage] = None  # keep reference
        self._last_preview_path: str = ""

        self._build_ui()

    def _build_ui(self) -> None:
        # Top: folder selection
        top_frame = ttk.Frame(self.root, padding=10)
        top_frame.pack(side=tk.TOP, fill=tk.X)

        ttk.Label(top_frame, text="Папка:").pack(side=tk.LEFT)
        entry = ttk.Entry(top_frame, textvariable=self.folder_var)
        entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(5, 5))

        ttk.Button(top_frame, text="Выбрать...", command=self.choose_folder).pack(
            side=tk.LEFT
        )

        # Settings
        settings_frame = ttk.Frame(self.root, padding=10)
        settings_frame.pack(side=tk.TOP, fill=tk.X)

        recursive_cb = ttk.Checkbutton(
            settings_frame,
            text="Рекурсивно (включая подпапки)",
            variable=self.recursive_var,
        )
        recursive_cb.grid(row=0, column=0, sticky="w")

        ttk.Label(settings_frame, text="Алгоритм:").grid(row=0, column=1, padx=(15, 5))
        algo_combo = ttk.Combobox(
            settings_frame,
            textvariable=self.algo_var,
            values=["md5", "sha1", "sha256", "sha512"],
            state="readonly",
            width=10,
        )
        algo_combo.grid(row=0, column=2, sticky="w")

        mode_frame = ttk.LabelFrame(settings_frame, text="Что хэшировать")
        mode_frame.grid(row=1, column=0, columnspan=3, pady=(10, 0), sticky="w")

        ttk.Radiobutton(
            mode_frame,
            text="Только содержимое файла",
            variable=self.mode_var,
            value="content",
        ).pack(anchor="w")

        ttk.Radiobutton(
            mode_frame,
            text="Содержимое + имя файла",
            variable=self.mode_var,
            value="content_name",
        ).pack(anchor="w")

        self.run_button = ttk.Button(
            settings_frame, text="Найти дубликаты", command=self.start_scan
        )
        self.run_button.grid(row=0, column=3, padx=(20, 0))

        # Results area: list (scrollable) + resizable preview panel
        results_container = ttk.Frame(self.root, padding=(10, 0, 10, 0))
        results_container.pack(side=tk.TOP, fill=tk.BOTH, expand=True)

        paned = ttk.PanedWindow(results_container, orient=tk.HORIZONTAL)
        paned.pack(fill=tk.BOTH, expand=True)

        list_frame = ttk.Frame(paned)
        paned.add(list_frame, weight=1)

        self.canvas = tk.Canvas(list_frame, borderwidth=0)
        self.results_frame = ttk.Frame(self.canvas)
        vsb = ttk.Scrollbar(list_frame, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=vsb.set)

        vsb.pack(side=tk.RIGHT, fill=tk.Y)
        self.canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        self.canvas_frame = self.canvas.create_window(
            (0, 0), window=self.results_frame, anchor="nw"
        )

        self.results_frame.bind("<Configure>", self._on_frame_configure)
        self.canvas.bind("<Configure>", self._on_canvas_configure)

        # Панель предпросмотра (размер меняется перетаскиванием границы)
        preview_frame = ttk.LabelFrame(paned, text="Предпросмотр", padding=5)
        paned.add(preview_frame, weight=0)
        self.preview_frame = preview_frame
        self.preview_placeholder = ttk.Label(
            preview_frame,
            text="Клик по файлу в списке" + ("" if _HAS_PILLOW else "\n(установите Pillow для предпросмотра)"),
        )
        self.preview_placeholder.pack(pady=5)
        self.preview_label = tk.Label(
            preview_frame,
            bg="#e0e0e0",
            relief=tk.SUNKEN,
        )
        self.preview_label.pack(fill=tk.BOTH, expand=True, pady=5)
        preview_frame.bind("<Configure>", self._on_preview_configure)

        # Bottom: status and delete button
        bottom_frame = ttk.Frame(self.root, padding=10)
        bottom_frame.pack(side=tk.BOTTOM, fill=tk.X)

        self.status_label = ttk.Label(bottom_frame, textvariable=self.status_var)
        self.status_label.pack(side=tk.LEFT)

        ttk.Button(
            bottom_frame, text="Удалить выбранные файлы", command=self.delete_selected
        ).pack(side=tk.RIGHT)
        ttk.Button(
            bottom_frame,
            text="Выбрать все кроме последнего в группе",
            command=self._select_all_except_last_in_each_group,
        ).pack(side=tk.RIGHT, padx=(0, 8))

    def _on_frame_configure(self, event: tk.Event) -> None:
        # Reset the scroll region to encompass the inner frame
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))

    def _on_canvas_configure(self, event: tk.Event) -> None:
        # Resize inner frame to match canvas width
        canvas_width = event.width
        self.canvas.itemconfig(self.canvas_frame, width=canvas_width)

    def _on_preview_configure(self, event: tk.Event) -> None:
        """При изменении размера панели предпросмотра — перерисовать изображение."""
        if self._last_preview_path and event.width > 10 and event.height > 10:
            ext = Path(self._last_preview_path).suffix.lower()
            if ext in IMAGE_EXTENSIONS and _HAS_PILLOW:
                size = max(PREVIEW_MIN_SIZE, min(event.width, event.height))
                self._show_preview(self._last_preview_path, (size, size))

    def choose_folder(self) -> None:
        folder = filedialog.askdirectory()
        if folder:
            self.folder_var.set(folder)

    def start_scan(self) -> None:
        folder = self.folder_var.get().strip()
        if not folder:
            messagebox.showwarning("Нет папки", "Выберите папку для сканирования.")
            return

        root_path = Path(folder)
        if not root_path.exists() or not root_path.is_dir():
            messagebox.showerror("Ошибка", "Указанная папка не существует.")
            return

        if self._scan_thread and self._scan_thread.is_alive():
            messagebox.showinfo(
                "Сканирование",
                "Сканирование уже выполняется. Дождитесь окончания.",
            )
            return

        include_name = self.mode_var.get() == "content_name"
        algorithm = self.algo_var.get()
        recursive = self.recursive_var.get()

        self.status_var.set("Сканирование...")
        self.run_button.configure(state=tk.DISABLED)
        self.clear_results()

        def worker() -> None:
            try:
                duplicates = find_duplicates(
                    root=root_path,
                    recursive=recursive,
                    algorithm=algorithm,
                    include_name=include_name,
                )
            except Exception as exc:  # noqa: BLE001
                self.root.after(
                    0, lambda: self._on_scan_error(str(exc) or "Неизвестная ошибка")
                )
                return

            self.root.after(0, lambda: self._on_scan_finished(duplicates))

        self._scan_thread = threading.Thread(target=worker, daemon=True)
        self._scan_thread.start()

    def _on_scan_error(self, message: str) -> None:
        self.run_button.configure(state=tk.NORMAL)
        self.status_var.set("Ошибка при сканировании")
        messagebox.showerror("Ошибка", message)

    def _on_scan_finished(self, duplicates: Dict[str, List[Path]]) -> None:
        # Convert paths to str for storing in tkinter variables
        self.current_duplicates = {
            h: [str(p) for p in paths] for h, paths in duplicates.items()
        }
        self.display_results()

        groups_count = len(self.current_duplicates)
        files_count = sum(len(v) for v in self.current_duplicates.values())
        if groups_count == 0:
            self.status_var.set("Дубликаты не найдены")
        else:
            self.status_var.set(
                f"Найдено групп дубликатов: {groups_count}, файлов: {files_count}"
            )
        self.run_button.configure(state=tk.NORMAL)

    def _show_preview(self, path: str, max_size: Optional[Tuple[int, int]] = None) -> None:
        """Показать предпросмотр файла в панели справа (если это изображение)."""
        self.preview_placeholder.pack(pady=5)
        self._preview_image_ref = None
        self.preview_label.config(image="")
        self._last_preview_path = path
        if not path:
            self.preview_placeholder.config(
                text="Клик по файлу в списке" + ("" if _HAS_PILLOW else "\n(установите Pillow для предпросмотра)")
            )
            return

        ext = Path(path).suffix.lower()
        if ext not in IMAGE_EXTENSIONS:
            self.preview_placeholder.config(text="Не изображение")
            return

        if not _HAS_PILLOW:
            self.preview_placeholder.config(text="Установите Pillow для предпросмотра")
            return

        if max_size is None:
            w = self.preview_frame.winfo_width()
            h = self.preview_frame.winfo_height()
            size = max(PREVIEW_MIN_SIZE, min(w or PREVIEW_MIN_SIZE, h or PREVIEW_MIN_SIZE))
            max_size = (size, size)
        try:
            img = Image.open(path)
            resample = getattr(Image, "Resampling", Image).LANCZOS
            img.thumbnail(max_size, resample)
            if img.mode == "RGBA":
                bg = Image.new("RGB", img.size, (255, 255, 255))
                bg.paste(img, mask=img.split()[-1])
                img = bg
            elif img.mode != "RGB":
                img = img.convert("RGB")
            self._preview_image_ref = PILPhotoImage(img)
            self.preview_label.config(image=self._preview_image_ref)
            self.preview_placeholder.pack_forget()
        except Exception:  # noqa: BLE001
            self.preview_placeholder.config(text="Не удалось загрузить изображение")

    def clear_results(self) -> None:
        for child in self.results_frame.winfo_children():
            child.destroy()
        self.file_vars.clear()
        self._show_preview("")  # сбросить превью

    def display_results(self) -> None:
        self.clear_results()

        if not self.current_duplicates:
            ttk.Label(self.results_frame, text="Дубликаты не найдены.").pack(
                anchor="w", pady=5
            )
            return

        for file_hash, paths in sorted(self.current_duplicates.items()):
            if len(paths) < 2:
                continue

            group_label = ttk.Label(
                self.results_frame,
                text=f"Хэш: {file_hash} ({len(paths)} файла)",
                style="HashGroup.TLabel",
            )
            group_label.pack(anchor="w", pady=(10, 0))

            for p_str in paths:
                var = tk.BooleanVar(value=False)
                self.file_vars[p_str] = var

                row_frame = ttk.Frame(self.results_frame)
                row_frame.pack(anchor="w", padx=20)
                cb = ttk.Checkbutton(
                    row_frame,
                    text=p_str,
                    variable=var,
                )
                cb.pack(side=tk.LEFT, anchor="w")
                row_frame.bind(
                    "<Button-1>",
                    lambda e, path=p_str: self._show_preview(path),
                )
                cb.bind(
                    "<Button-1>",
                    lambda e, path=p_str: self._show_preview(path),
                )

    def _select_all_except_last_in_each_group(self) -> None:
        """В каждой группе дубликатов отметить все файлы кроме последнего."""
        for paths in self.current_duplicates.values():
            for p_str in paths[:-1]:
                if p_str in self.file_vars:
                    self.file_vars[p_str].set(True)

    def delete_selected(self) -> None:
        selected_paths = [p for p, var in self.file_vars.items() if var.get()]
        if not selected_paths:
            messagebox.showinfo("Удаление", "Не выбрано ни одного файла для удаления.")
            return

        if not messagebox.askyesno(
            "Подтверждение удаления",
            f"Вы уверены, что хотите удалить {len(selected_paths)} файлов?",
        ):
            return

        errors: List[str] = []
        removed_set = set()

        for p_str in selected_paths:
            try:
                if os.path.isfile(p_str):
                    os.remove(p_str)
                    removed_set.add(p_str)
            except OSError as exc:
                errors.append(f"{p_str}: {exc}")

        if errors:
            messagebox.showerror(
                "Ошибки при удалении", "Не удалось удалить некоторые файлы:\n\n" + "\n".join(errors)
            )

        # Update duplicates structure by removing deleted files
        new_duplicates: Dict[str, List[str]] = {}
        for h, paths in self.current_duplicates.items():
            remaining = [p for p in paths if p not in removed_set]
            if len(remaining) > 1:
                new_duplicates[h] = remaining

        self.current_duplicates = new_duplicates
        self.display_results()

        if not self.current_duplicates:
            self.status_var.set("Дубликаты удалены. Остальных дубликатов не осталось.")
        else:
            groups_count = len(self.current_duplicates)
            files_count = sum(len(v) for v in self.current_duplicates.values())
            self.status_var.set(
                f"Осталось групп дубликатов: {groups_count}, файлов: {files_count}"
            )


def main() -> None:
    root = tk.Tk()
    app = HashGuiApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()

