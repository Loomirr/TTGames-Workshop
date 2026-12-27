"""Double-click, or drop a FIB on this launcher."""
import ctypes
import multiprocessing
import os
from pathlib import Path
import sys
import tkinter as tk
from tkinter import filedialog, font, messagebox, simpledialog, ttk

from convert import find_ffmpeg
from extract import FOLDER, VERSION, Extra, destination, end_together, export, listed, main, run, scan

FORMATS = {
    'textures': ('Textures', {'PNG': 'png', 'TGA': 'tga', 'DDS (with mipmaps)': 'dds',
                              'JPEG': 'jpg'}),
    'music': ('Music', {'MP3': 'mp3', 'OGG': 'ogg'}),
    'sounds': ('Sound effects', {'WAV': 'wav', 'OGG': 'ogg', 'MP3': 'mp3'}),
    'video': ('Video', {'MP4': 'mp4'}),
    'tables': ('Text and tables', {'CSV (Excel)': 'csv'}),
}

TIPS = {
    'music': 'The game already stores its music as WAV, so extracting gives you WAV files without '
             'converting. Choose MP3 or OGG if you also want smaller copies.\n\n'
             'Sound effects are separate because they use a game format that does need converting.',
    'sounds': 'Sound effects, voices and ambient sounds are stored as BWAV, a game format most '
              'players cannot open. Convert them to WAV, OGG or MP3 to listen to them.\n\n'
              'Music is separate because it is already WAV.',
}

TYPES = {
    'btga': 'Texture', 'wav': 'Music', 'bwav': 'Sound effect', 'moflex': 'Cutscene',
    'bfnmdl': 'Model', 'bfnanm': 'Animation', 'bfnskl': 'Skeleton', 'character': 'Character',
    'level': 'Level', 'object': 'Game object', 'room-list': 'Room list', 'cam': 'Camera',
    'bxaml': 'Menu layout', 'loc': 'Game text',
    'txt': 'Text file', 'tnf': 'Font layout', 'bxls': 'Spreadsheet', 'bprt': 'Particles',
    'customchar': 'Character parts', 'nsc': 'DS screen layout', 'icon': 'HOME Menu',
    'banner': 'HOME Menu', 'logo': 'HOME Menu',
}
ALL = 'All types'

EMPTY, CHECKED = '\u2610', '\u2611'

# When a dropdown closes because the user switched to another program, Tk forces the focus back
# to it. Windows refuses and flashes the taskbar button instead. Asking without force restores
# the focus just the same while this program is in front, and never flashes.
QUIET_FOCUS = '''
proc ::ttk::RestoreGrab {w} {
    variable Grab
    if {![info exists Grab($w)]} { return }
    foreach script $Grab($w) {
        catch [string map {{focus -force} focus} $script]
    }
    unset Grab($w)
}
'''


def repaint_less(window):
    """Stop Windows repainting everything at each step of a resize.

    Tk registers its window classes with CS_HREDRAW and CS_VREDRAW, so any size change repaints
    the whole window several times, including widgets that did not change. Widgets already redraw
    themselves when their own size changes. This affects only this program.
    """
    if sys.platform != 'win32':
        return
    user = ctypes.WinDLL('user32')
    user.GetParent.argtypes = [ctypes.c_void_p]
    user.GetParent.restype = ctypes.c_void_p
    user.GetClassLongW.argtypes = [ctypes.c_void_p, ctypes.c_int]
    user.GetClassLongW.restype = ctypes.c_uint32
    user.SetClassLongW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_uint32]
    window.update_idletasks()
    inner = window.winfo_id()
    for handle in (inner, user.GetParent(inner)):
        style = user.GetClassLongW(handle, -26)
        if style:
            user.SetClassLongW(handle, -26, style & ~3)


def shorten(text, width, measure):
    """Fit text on one line, dropping the middle so a file's name stays readable."""
    if measure(text) <= width:
        return text
    low, high = 0, len(text)
    while low < high:
        keep = (low + high + 1)//2
        if measure(text[:keep//3] + '\u2026' + text[len(text)-(keep-keep//3):]) <= width:
            low = keep
        else:
            high = keep - 1
    return text[:low//3] + '\u2026' + text[len(text)-(low-low//3):]


class Taskbar:
    """Progress on the taskbar button, as File Explorer shows it. Does nothing elsewhere."""
    NONE, NORMAL, ERROR = 0, 2, 4

    def __init__(self, window):
        self.window, self.com = window, None
        if sys.platform != 'win32':
            return
        ole = ctypes.OleDLL('ole32')
        com = ctypes.c_void_p()
        guid = ctypes.c_byte*16
        ids = guid(), guid()
        try:
            for text, target in zip(('{56FDF344-FD6D-11D0-958A-006097C9A090}',
                                     '{EA1AFB91-9E28-4B86-90E9-9E9F8A5EEFAF}'), ids):
                ole.CLSIDFromString(ctypes.c_wchar_p(text), ctypes.byref(target))
            ole.OleInitialize(None)
            ole.CoCreateInstance(ctypes.byref(ids[0]), None, 1, ctypes.byref(ids[1]),
                                 ctypes.byref(com))
            self.com = com
            self.call(3)  # HrInit
        except OSError:
            self.com = None

    def call(self, slot, *args):
        table = ctypes.cast(self.com, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
        kinds = [ctypes.c_void_p] + [type(a) for a in args]
        return ctypes.WINFUNCTYPE(ctypes.c_long, *kinds)(table[slot])(self.com, *args)

    def button(self):
        return ctypes.c_void_p(int(self.window.wm_frame(), 16))

    def value(self, part):
        if self.com:
            return self.call(9, self.button(), ctypes.c_uint64(int(part*1000)),
                             ctypes.c_uint64(1000))

    def state(self, flag):
        if self.com:
            return self.call(10, self.button(), ctypes.c_int(flag))


class Tip:
    """A small raised (?) that explains the option beside it while the mouse is over it."""
    def __init__(self, parent, message):
        self.message = message
        self.box = None
        self.mark = tk.Label(parent, text='(?)', font=('Segoe UI', 7), fg='#1a6fc4', bd=0,
                             padx=0, pady=0, cursor='question_arrow')
        self.mark.pack(side='left', anchor='n')
        self.mark.bind('<Enter>', self.show)
        self.mark.bind('<Leave>', self.hide)
        self.mark.bind('<Destroy>', self.hide)

    def show(self, event=None):
        self.hide()
        self.box = box = tk.Toplevel(self.mark)
        box.wm_overrideredirect(True)  # no title bar or taskbar button, and never takes focus
        tk.Label(box, text=self.message, justify='left', wraplength=300, bg='#ffffe8', fg='black',
                 relief='solid', bd=1, padx=8, pady=6).pack()
        box.update_idletasks()
        window = self.mark.winfo_toplevel()
        right = window.winfo_rootx() + window.winfo_width() - box.winfo_reqwidth()
        x = max(window.winfo_rootx(), min(self.mark.winfo_rootx(), right))
        box.wm_geometry(f'+{x}+{self.mark.winfo_rooty() + self.mark.winfo_height() + 4}')

    def hide(self, event=None):
        if self.box:
            self.box.destroy()
            self.box = None


PROGRAM = Path(sys.executable if getattr(sys, 'frozen', False) else __file__).resolve().parent
SETTINGS = PROGRAM/'Clone Wars Extractor.ini'
PREFIX = '[Clone Wars Extractor]\nOpenFolder='


def last_folder():
    try:
        with SETTINGS.open(encoding='utf8') as file:
            text = file.read(32768)
        if text.startswith(PREFIX):
            folder = Path(text[len(PREFIX):].rstrip('\n'))
            if folder.is_absolute() and folder.is_dir():
                return folder
    except (OSError, ValueError):
        pass
    return PROGRAM


def remember(folder):
    try:
        if SETTINGS.is_symlink():
            return
        if SETTINGS.exists():
            with SETTINGS.open(encoding='utf8') as file:
                if file.read(len(PREFIX)) != PREFIX:
                    return
        SETTINGS.write_text(PREFIX + str(folder) + '\n', encoding='utf8')
    except OSError:
        pass  # Opening a game still works in a read-only installation.


class OpenFolderDialog(simpledialog.Dialog):
    """Only Yes opens the folder. The native Windows Yes/No box disables Close."""

    def __init__(self, parent, title, summary, dest):
        self.prompt = f'{summary}\n\nOpen the folder?\n{dest}'
        super().__init__(parent, title)

    def body(self, frame):
        self.resizable(False, False)
        ttk.Label(frame, text=self.prompt, wraplength='340p', padding=12).pack()

    def buttonbox(self):
        buttons = ttk.Frame(self, padding=(16, 0, 16, 12))
        buttons.pack(anchor='e')
        yes = ttk.Button(buttons, text='Yes', command=self.ok)
        no = ttk.Button(buttons, text='No', command=self.cancel)
        yes.pack(side='left', padx=(0, 6))
        no.pack(side='left')
        self.initial_focus = yes
        yes.bind('<Return>', self.ok)
        no.bind('<Return>', self.cancel)
        self.bind('<Escape>', self.cancel)

    def apply(self):
        self.result = True


class Explorer:
    def __init__(self, window):
        self.window = window
        window.tk.eval(QUIET_FOCUS)
        repaint_less(window)
        window.title('LEGO Star Wars III: The Clone Wars · Nintendo 3DS | FUSE Extractor ' + VERSION)
        window.minsize(760, 520)
        panel = ttk.Frame(window, padding=16)
        panel.pack(fill='both', expand=True)
        self.status = tk.StringVar(value='Open a decrypted .cci or .fib file.')
        self.source = None
        self.job = self.pipe = self.reader = None
        self.busy = self.closing = False
        self.controls = []
        toolbar = ttk.Frame(panel)
        toolbar.pack(fill='x')
        for label, action in [('Open…', self.choose),
                              ('Extract selected', lambda: self.start(checked=True)),
                              ('Extract all', self.start)]:
            button = ttk.Button(toolbar, text=label, command=action)
            button.pack(side='left', padx=3)
            self.controls.append(button)
        self.pick = self.controls[1]
        self.cancel = ttk.Button(toolbar, text='Cancel', command=self.halt, state='disabled')
        self.cancel.pack(side='right')
        self.media(panel)
        line = ttk.Frame(panel)
        line.pack(fill='x', pady=10)
        self.show = tk.StringVar(value=ALL)
        self.filter = ttk.Combobox(line, textvariable=self.show, values=[ALL], width=21,
                                   state='disabled')
        self.filter.pack(side='right')
        self.filter.bind('<<ComboboxSelected>>', self.arrange)
        ttk.Label(line, text='Show').pack(side='right', padx=(12, 4))
        # Always one line: a long file name must not change the window's layout.
        label = self.label = ttk.Label(line, width=1)
        label.pack(side='left', fill='x', expand=True)
        label.bind('<Configure>', self.fit)
        self.status.trace_add('write', self.fit)
        self.bar = ttk.Progressbar(panel)
        self.bar.pack(fill='x', pady=(0, 8))
        grid = ttk.Frame(panel)
        grid.pack(fill='both', expand=True)
        # Without the unused padding element every cell draws faster, so resizing is smoother.
        ttk.Style(window).layout('Treeview.Cell', [('Treeitem.text', {'sticky': 'nswe'})])
        cols = ('Check', 'Index', 'File', 'Type', 'Decoded bytes', 'Storage')
        self.table = ttk.Treeview(grid, columns=cols, show='headings', selectmode='extended')
        for col in cols:
            self.table.heading(col, text=col, command=lambda col=col: self.sort(col))
            self.table.column(col, anchor='w' if col == 'File' else 'center', width={
                'Index': 60, 'File': 330, 'Type': 130}.get(col, 100))
        self.table.heading('Check', text=EMPTY, command=self.check_all)
        self.table.column('Check', width=40, minwidth=40, stretch=False)
        # A check is the table's selection. Rows hidden by the filter keep theirs in `checked`.
        self.checked = set()
        self.rows = {}  # every row's sortable values, including hidden rows
        self.shown = set()
        self.order = 'Index', False
        self.anchor = None
        self.menu = tk.Menu(window, tearoff=False)
        self.menu.add_command(label='Size all columns to fit', command=self.fit_columns)
        self.selection_menu = tk.Menu(window, tearoff=False)
        self.selection_menu.add_command(label='Select all', command=lambda: self.check_all(True))
        self.selection_menu.add_command(label='Deselect all', command=lambda: self.check_all(False))
        self.drag_row = self.scroll_timer = None
        self.table.bind('<Button-3>', self.context_menu)
        self.table.bind('<Button-1>', self.click)
        self.table.bind('<B1-Motion>', self.drag)
        self.table.bind('<ButtonRelease-1>', self.end_drag)
        self.table.bind('<space>', self.toggle_focused)
        self.table.bind('<Return>', self.toggle_focused)
        self.table.bind('<Up>', lambda event: self.step(-1))
        self.table.bind('<Down>', lambda event: self.step(1))
        self.table.bind('<<TreeviewSelect>>', self.show_checks)
        scroll = ttk.Scrollbar(grid, command=self.table.yview)
        horizontal = ttk.Scrollbar(grid, orient='horizontal', command=self.table.xview)

        def scroll_columns(first, last):
            horizontal.set(first, last)
            if float(first) > 0 or float(last) < 1:
                if not horizontal.winfo_manager():
                    horizontal.pack(side='bottom', fill='x', before=self.table)
            else:
                horizontal.pack_forget()

        self.table.configure(yscrollcommand=scroll.set, xscrollcommand=scroll_columns)
        scroll.pack(side='right', fill='y')
        self.table.pack(side='left', fill='both', expand=True)
        window.protocol('WM_DELETE_WINDOW', self.close)
        self.taskbar = Taskbar(window)
        if len(sys.argv) == 2:
            self.load(sys.argv[1])

    def fit(self, *event):
        measure = font.nametofont('TkDefaultFont').measure
        self.label.configure(text=shorten(self.status.get(), self.label.winfo_width(), measure))

    def media(self, panel):
        """Conversion toggles; native files are always kept."""
        box = ttk.LabelFrame(panel, text='Also convert to common formats', padding=8)
        box.pack(fill='x', pady=(10, 0))
        self.formats = {}
        for i, (key, (label, choices)) in enumerate(FORMATS.items()):
            enabled = tk.BooleanVar(value=False)
            choice = tk.StringVar(value=next(iter(choices)))
            cell = ttk.Frame(box)
            check = ttk.Checkbutton(cell, text=label, variable=enabled)
            check.pack(side='left')
            if key in TIPS:
                Tip(cell, TIPS[key])
            row, column = divmod(i, 3)
            cell.grid(row=row, column=2*column, sticky='w', padx=(14 if column else 0, 4))
            combo = ttk.Combobox(box, textvariable=choice, values=list(choices),
                                 state='readonly', width=21)
            combo.grid(row=row, column=2*column+1, pady=2)
            self.formats[key] = enabled, choice, choices
            self.controls.append(check)
        self.ffmpeg = find_ffmpeg()
        self.tool = tk.StringVar()
        if self.ffmpeg:
            return
        # Only a source checkout can lack it; the download includes it.
        ttk.Label(box, textvariable=self.tool).grid(row=2, column=0, columnspan=5, sticky='w',
                                                   pady=(8, 0))
        button = ttk.Button(box, text='Locate converter\u2026', command=self.locate)
        button.grid(row=2, column=5, sticky='e', pady=(8, 0))
        self.controls.append(button)
        self.describe()

    def describe(self):
        self.tool.set(f'Converter: {self.ffmpeg}' if self.ffmpeg else
                      'Converter not found. It is needed only for MP4, MP3, OGG and JPEG.')

    def locate(self):
        path = filedialog.askopenfilename(title='Choose the converter', filetypes=[
            ('Converter', 'ffmpeg.exe ffmpeg'), ('All', '*')])
        if path:
            self.ffmpeg = path
            self.describe()
        return bool(path)

    def options(self):
        """Selected formats, or None when a required converter was not provided."""
        result = {key: choices[choice.get()] for key, (enabled, choice, choices)
                  in self.formats.items() if enabled.get()}
        needed = 'video' in result or result.get('textures') == 'jpg' or (
            'music' in result or result.get('sounds') in ('ogg', 'mp3'))
        if needed and not self.ffmpeg:
            messagebox.showinfo('Converter needed', 'MP4, MP3, OGG and JPEG need a separate '
                                'converter. Choose ffmpeg.exe next, or cancel and pick '
                                'PNG/TGA/DDS and WAV, with Music off.')
            if not self.locate():
                return None
        return dict(result, ffmpeg=self.ffmpeg) if result else {}

    def click(self, event):
        """A click anywhere on a row checks or unchecks it; Shift checks every row in between."""
        self.end_drag()
        if self.table.identify_region(event.x, event.y) == 'separator':
            for column in self.table['columns'][1:]:
                self.table.column(column, minwidth=20)
            return None
        row = self.table.identify_row(event.y)
        if not row or self.table.identify_region(event.x, event.y) != 'cell':
            return None  # headings and column edges behave as usual
        self.table.focus_set()
        self.table.focus(row)
        if event.state & 1 and self.anchor and self.table.exists(self.anchor):
            a, b = sorted((self.table.index(self.anchor), self.table.index(row)))
            self.table.selection_add(self.table.get_children()[a:b+1])
        else:
            self.table.selection_toggle(row)
            self.anchor = row
            if self.table.identify_column(event.x) == '#1':
                self.drag_row = row
                self.visited = {row}
        return 'break'

    def end_drag(self, event=None):
        if self.scroll_timer is not None:
            self.table.after_cancel(self.scroll_timer)
            self.scroll_timer = None
        if self.drag_row is not None:
            self.drag_row = None
            self.visited.clear()
            return 'break'

    def drag(self, event):
        """Toggle each crossed checkbox once, including rows skipped by fast motion."""
        if self.drag_row is None:
            return
        table = self.table
        if self.scroll_timer is not None:
            table.after_cancel(self.scroll_timer)
            self.scroll_timer = None
        count = len(self.display_order)
        first = self.display_order[round(table.yview()[0] * count)]
        bounds = table.bbox(first)
        if not bounds:
            return 'break'
        top = bounds[1]
        direction = 1 if event.y >= table.winfo_height() - 2 else -1 if event.y < top else 0
        if direction:
            before = table.yview()
            table.yview_scroll(direction, 'units')
            if table.yview() != before:
                self.scroll_timer = table.after(65, self.drag, event)
        row = table.identify_row(max(top + 1, min(event.y, table.winfo_height() - 3)))
        if not row:
            row = self.display_order[max(0, round(table.yview()[1] * count) - 1)]
        if row != self.drag_row:
            a, b = sorted((table.index(self.drag_row), table.index(row)))
            crossed = [r for r in self.display_order[a:b+1] if r not in self.visited]
            if crossed:
                table.selection_toggle(crossed)
                self.visited.update(crossed)
            self.drag_row = self.anchor = row
            table.focus(row)
        return 'break'

    def toggle_focused(self, event):
        row = self.table.focus()
        if row:
            self.table.selection_toggle(row)
            self.anchor = row
        return 'break'

    def step(self, direction):
        """Arrow keys move between rows without touching the checks."""
        row = self.table.focus()
        row = (self.table.next if direction > 0 else self.table.prev)(row) if row else ''
        if row:
            self.table.focus(row)
            self.table.see(row)
        return 'break'

    def check_all(self, select=None):
        rows = self.table.get_children()
        if select is None:
            select = len(self.table.selection()) != len(rows)
        self.table.selection_set(rows if select else ())

    def show_checks(self, event=None):
        now = set(self.table.selection()) | (self.checked - self.shown)
        for row in self.checked ^ now:
            if self.table.exists(row):
                self.table.set(row, 'Check', CHECKED if row in now else EMPTY)
        self.checked = now
        self.table.heading('Check', text=CHECKED if self.shown and self.shown <= now else EMPTY)
        self.pick.configure(text=f'Extract selected ({len(now):,})' if now else 'Extract selected')

    def context_menu(self, event):
        self.end_drag()
        if self.table.identify_region(event.x, event.y) in ('heading', 'separator'):
            self.menu.tk_popup(event.x_root, event.y_root)
        elif self.shown:
            self.selection_menu.tk_popup(event.x_root, event.y_root)
        return 'break'

    def fit_columns(self):
        """Make every column as wide as its longest text among the rows shown."""
        style = ttk.Style(self.window)
        body, head = (font.nametofont(style.lookup(name, 'font') or default).measure
                      for name, default in (('Treeview', 'TkDefaultFont'),
                                            ('Heading', 'TkHeadingFont')))
        self.table.column('Check', width=max(40, head(CHECKED) + 16, body(CHECKED) + 16))
        for column in self.table['columns'][1:]:
            texts = {self.table.set(row, column) for row in self.shown}
            if column == 'Type' and '' in {self.rows[r]['Type'] for r in self.shown}:
                texts.update(TYPES.values())
            width = max(head(column + ' \u25b2'), max(map(body, texts), default=0)) + 16
            self.table.column(column, width=width, minwidth=width)
        self.table.xview_moveto(0)

    def sort(self, column):
        """Sort by a heading; clicking the same heading again reverses the order."""
        self.order = column, self.order[0] == column and not self.order[1]
        self.arrange()

    def arrange(self, event=None):
        """Show the rows of the chosen type in the chosen order."""
        self.end_drag()
        self.show_checks()  # take in checks made since the last update, before rows are hidden
        column, backwards = self.order
        for name in self.table['columns'][1:]:
            arrow = (' \u25bc' if backwards else ' \u25b2') if name == column else ''
            self.table.heading(name, text=name + arrow)
        chosen = self.show.get()
        rows = [row for row, values in self.rows.items() if chosen in (ALL, values['Type'])]
        rows.sort(key=lambda row: self.rows[row]['Index'])
        rows.sort(key=lambda row: self.rows[row][column], reverse=backwards)
        self.table.set_children('', *rows)
        self.display_order = rows
        self.shown = set(rows)
        self.anchor = None
        if self.table.focus() not in self.shown:
            self.table.focus('')
        self.table.selection_set([row for row in rows if row in self.checked])
        self.table.yview_moveto(0)
        self.show_checks()

    def end_scan(self):
        if self.reader:
            self.reader.terminate()
            self.reader = None

    def identify(self, path):
        """Fill in the Type column in the background; the list is usable meanwhile."""
        self.end_scan()
        self.known = {}
        found, child = multiprocessing.Pipe(duplex=False)
        reader = self.reader = multiprocessing.Process(
            target=scan, args=(child, path), daemon=True)
        reader.start()
        child.close()

        def update():
            if reader is not self.reader:
                return
            batch = ()
            try:
                if found.poll():
                    batch = found.recv()
            except (EOFError, OSError):
                batch = None
            if batch is None:
                self.reader = None
                present = sorted({values['Type'] for values in self.rows.values()} - {''})
                self.filter.configure(values=[ALL, *present], state='readonly')
                if self.order[0] == 'Type':
                    self.arrange()
                return
            for index, kind in batch:
                row, name = str(index), TYPES.get(kind, 'Unknown')
                self.known[index] = kind
                self.rows[row]['Type'] = name
                self.table.set(row, 'Type', name)
            self.window.after(5 if batch else 50, update)

        update()

    def halt(self):
        self.stop.set()
        self.cancel.configure(state='disabled')
        self.status.set('Stopping\u2026')

    def close(self):
        if self.busy:
            self.closing = True  # as soon as the export has stopped
            self.halt()
        else:
            self.end_scan()
            self.window.destroy()

    def choose(self):
        path = filedialog.askopenfilename(initialdir=str(last_folder()),
                                          filetypes=[('LEGO Star Wars III: The Clone Wars', '*.fib *.cci'), ('All', '*')])
        if path:
            self.load(path)

    def load(self, path):
        try:
            entries = run(path, None, 'list')
        except Exception as exc:
            messagebox.showerror('Cannot open archive', str(exc))
            return
        self.source = Path(path)
        remember(self.source.absolute().parent)
        self.table.delete(*self.rows)
        self.rows, self.checked, self.shown = {}, set(), set()
        self.show.set(ALL)
        self.filter.configure(values=[ALL], state='disabled')
        names = listed()
        for row in entries:
            if isinstance(row, Extra):
                name, storage = row.name.rsplit('/', 1)[-1], 'CCI file'
            else:
                flag = row.packed >> 30
                # Files whose name is unknown show the code they are stored under.
                name = names.get(f'{row.key:08x}', f'{row.key:08X}').rsplit('/', 1)[-1]
                storage = ('Raw', 'Compressed')[flag] if flag < 2 else 'Unsupported'
            iid = str(row.index)
            self.rows[iid] = {'Index': row.index, 'File': name, 'Type': '',
                              'Decoded bytes': row.size, 'Storage': storage}
            self.table.insert('', 'end', iid=iid, values=(
                EMPTY, row.index, name, '\u2026', f'{row.size:,}', storage))
        self.arrange()
        self.identify(path)
        self.status.set(f'{self.source.name} · {len(entries):,} records')

    def start(self, checked=False):
        if not self.source:
            self.choose()
            if not self.source:
                return
        selected = None
        if checked:
            self.show_checks()
            selected = set(map(int, self.checked))
            if not selected:
                messagebox.showinfo('Nothing selected', 'Check at least one file first.')
                return
        options = self.options()
        if options is None:
            return
        dest = PROGRAM / FOLDER
        try:
            existing = destination(dest)
        except (ValueError, OSError) as exc:
            messagebox.showerror('Cannot use the extraction folder', str(exc))
            return
        if existing and existing[1] and not messagebox.askyesno(
                'Replace extracted files?', f'{dest}\n\nReplace matching files from the previous '
                'extraction? This includes any edits you made to those files.', default='no'):
            return
        options['existing'] = existing
        self.stop = multiprocessing.Event()  # a new one, in case the last export was killed
        self.busy = True
        self.bar['value'] = 0
        self.status.set('Reading archive…')
        self.cancel.configure(state='normal')
        for button in self.controls:
            button.configure(state='disabled')

        self.taskbar.state(Taskbar.NORMAL)
        self.taskbar.value(0)
        self.dest = dest
        self.pipe, child = multiprocessing.Pipe(duplex=False)
        self.job = multiprocessing.Process(
            target=export, args=(child, self.stop, self.source, dest, 'extract', selected),
            kwargs=dict(options, known=self.known))  # not a daemon: it starts processes too
        self.job.start()
        child.close()
        self.window.after(80, self.update)

    def news(self):
        """The latest from the export, skipping progress that is already out of date."""
        latest = None
        try:
            while self.pipe.poll():
                latest = self.pipe.recv()
                if latest[0] != 'progress':
                    break
        except (EOFError, OSError):
            self.job.join(1)
            latest = 'error', f'The export stopped unexpectedly. Rename "{FOLDER}" and try again.'
        return latest

    def update(self):
        event, *args = self.news() or (None,)
        if event == 'progress':
            part, note = args
            if not self.stop.is_set():
                self.status.set(f'{int(part*100)}% · {note}')
            self.bar['value'] = part*100
            self.taskbar.value(part)
        elif event:
            self.pipe.close()
            self.busy = False
            if self.closing:
                self.close()
                return
            self.cancel.configure(state='disabled')
            for button in self.controls:
                button.configure(state='normal')
            if event == 'error':
                self.status.set('Stopped')
                self.taskbar.state(Taskbar.ERROR)
                messagebox.showerror('Could not complete operation', args[0])
                self.taskbar.state(Taskbar.NONE)
            else:
                result, dest = args[0], self.dest
                self.taskbar.state(Taskbar.NONE)
                incomplete = any(result.get(x) for x in (
                    'cancelled', 'failed', 'unsupported', 'conversion_failed'))
                title = 'Incomplete' if incomplete else 'Complete'
                summary = ' · '.join(f'{result[s]:,} {s}' for s in
                                     ('decoded', 'failed', 'unsupported', 'skipped',
                                      'converted', 'conversion_failed') if s in result)
                summary = summary.replace('_', ' ')
                self.status.set(title + ': ' + summary)
                if not incomplete:
                    self.bar['value'] = 100
                if OpenFolderDialog(self.window, title, summary, dest).result:
                    if hasattr(os, 'startfile'):
                        os.startfile(dest)
                    else:
                        messagebox.showinfo('Output', dest)
            return
        self.window.after(80, self.update)


if __name__ == '__main__':
    multiprocessing.freeze_support()
    end_together()
    if len(sys.argv) > 2:
        # The same commands as extract.py, without a window.
        sys.exit(main())
    app = tk.Tk()
    if getattr(sys, 'frozen', False) and sys.platform == 'win32':
        app.iconbitmap(default=sys.executable)  # the icon built into the program
    Explorer(app)
    app.mainloop()
