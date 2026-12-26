// PointDesk for Windows. The inspector only reads session metadata.
// Drawing is a mouse surface shown on demand, never an input hook.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Drawing.Imaging;
using System.IO;
using System.Runtime.InteropServices;
using System.Web.Script.Serialization;
using System.Windows.Forms;

internal static class Program
{
    [DllImport("user32.dll")] static extern bool SetProcessDpiAwarenessContext(IntPtr value);

    [STAThread]
    static int Main(string[] args)
    {
        if (args.Length == 1 && args[0] == "--self-test") return SelfTest();
        bool first;
        using (var instance = new System.Threading.Mutex(true, @"Local\PointDesk.Pill", out first))
        {
            if (!first) return 0;
            SetProcessDpiAwarenessContext(new IntPtr(-4)); // Per-monitor v2, physical pixel coordinates.
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            string profile = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
            if (String.IsNullOrEmpty(profile)) return 1;
            using (var panel = new PanelWindow(new Gate(Path.Combine(profile, ".pointdesk"))))
                Application.Run(panel);
        }
        return 0;
    }

    static int SelfTest()
    {
        // No forms, hotkeys, desktop access or user configuration in CI.
        foreach (int length in new[] { 10, 15, 20 })
        {
            var sample = new Stroke(Point.Empty, new Point(2, 2), 5, length);
            if (sample.Alpha(5) != 255 || sample.Alpha(5 + length) != 0 ||
                sample.Alpha(4.5 + length) <= 0 || sample.Alpha(4.5 + length) >= 255)
                return 1;
        }
        string path = Path.Combine(Path.GetTempPath(), "pointdesk-" + Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(path);
        try
        {
            var gate = new Gate(path);
            File.WriteAllText(Path.Combine(path, "paused"), "");
            string lease = Path.Combine(path, "input.lock");
            File.WriteAllText(lease, "old lease");
            using (var busy = File.Open(lease, FileMode.Open, FileAccess.ReadWrite, FileShare.None))
            {
                gate.SetEnabled(false);
                if (gate.Enabled || !gate.Paused) return 2;
                try { gate.SetEnabled(true); return 5; }
                catch (IOException) { if (gate.Enabled) return 6; }
            }
            gate.SetEnabled(true);
            if (!gate.Enabled || !gate.Paused || new FileInfo(lease).Length != 0) return 3;
            string sessions = Path.Combine(path, "sessions");
            Directory.CreateDirectory(sessions);
            var json = new JavaScriptSerializer();
            using (var current = Process.GetCurrentProcess())
            {
                foreach (int pid in new[] { current.Id, Int32.MaxValue })
                    File.WriteAllText(Path.Combine(sessions, pid + ".json"), json.Serialize(new {
                        pid, client = "Synthetic", mode = "demo", activity = "idle",
                        updated = Gate.Now, last = "capture", lastAt = Gate.Now
                    }));
                var live = gate.Clients();
                return live.Count == 1 && live[0].pid == current.Id ? 0 : 4;
            }
        }
        finally { Directory.Delete(path, true); }
    }
}

internal sealed class Gate
{
    readonly string root;
    internal Gate(string folder) { root = folder; }
    string Disabled { get { return Path.Combine(root, "disabled"); } }
    internal bool Enabled { get { return !File.Exists(Disabled); } }
    internal bool Paused { get { return File.Exists(Path.Combine(root, "paused")); } }

    internal void SetEnabled(bool enabled)
    {
        Directory.CreateDirectory(root);
        // Stop blocks new work even if an in-flight operation owns the lock.
        // Start must clear any prior reservation before it removes that marker.
        if (!enabled && Enabled)
            using (new FileStream(Disabled, FileMode.CreateNew, FileAccess.Write, FileShare.Read)) { }
        try
        {
            string path = Path.Combine(root, "input.lock");
            if (File.Exists(path) && (File.GetAttributes(path) & FileAttributes.ReparsePoint) != 0)
                throw new IOException("Unexpected lock file.");
            using (var file = new FileStream(path, FileMode.OpenOrCreate, FileAccess.ReadWrite, FileShare.ReadWrite))
            {
                file.Lock(0, 1); // Same nonblocking byte range as Gate.locked() in bridge.py.
                try
                {
                    file.SetLength(0);
                    if (enabled) File.Delete(Disabled);
                }
                finally { file.Unlock(0, 1); }
            }
        }
        catch (IOException) { if (enabled || Enabled) throw; }
        catch (UnauthorizedAccessException) { if (enabled || Enabled) throw; }
    }

    internal sealed class Session
    {
        public Session() { }
        public int pid { get; set; }
        public string client { get; set; }
        public string mode { get; set; }
        public string activity { get; set; }
        public double updated { get; set; }
        public string last { get; set; }
        public double lastAt { get; set; }
    }

    static readonly DateTime Epoch = new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc);
    static readonly JavaScriptSerializer Json = new JavaScriptSerializer { MaxJsonLength = 8192, RecursionLimit = 4 };
    internal static double Now { get { return (DateTime.UtcNow - Epoch).TotalSeconds; } }

    internal List<Session> Clients()
    {
        var output = new List<Session>();
        string directory = Path.Combine(root, "sessions");
        if (!Directory.Exists(directory)) return output;
        string[] files;
        try { files = Directory.GetFiles(directory, "*.json"); }
        catch (IOException) { return output; }
        catch (UnauthorizedAccessException) { return output; }
        foreach (string file in files)
        {
            int pid;
            if (!Int32.TryParse(Path.GetFileNameWithoutExtension(file), out pid) || pid <= 0) continue;
            try
            {
                Session s;
                using (var stream = new FileStream(file, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete))
                using (var reader = new StreamReader(stream))
                {
                    if (stream.Length > 8192) continue;
                    s = Json.Deserialize<Session>(reader.ReadToEnd());
                }
                if (s == null || s.pid != pid || String.IsNullOrEmpty(s.client) || s.client.Length > 80) continue;
                using (var process = Process.GetProcessById(pid))
                {
                    if (process.HasExited || (process.StartTime.ToUniversalTime() - Epoch).TotalSeconds > s.updated + 1)
                        continue;
                }
                output.Add(s);
            }
            catch (Exception)
            {
                // A peer may exit or replace its metadata at any point. Ignore invalid entries.
            }
        }
        return output;
    }
}

internal sealed class Stroke
{
    internal readonly Point A, B;
    readonly double birth, lifetime;
    internal Stroke(Point start, Point end, double now, int seconds) { A = start; B = end; birth = now; lifetime = seconds; }
    internal int Alpha(double now)
    {
        double t = Math.Max(0, Math.Min(1, (now - birth) / lifetime));
        t *= t;
        return (int)Math.Round(255 * (1 - t) * (1 - t) * (1 + 2 * t));
    }
    internal Rectangle Bounds
    {
        get { return Rectangle.FromLTRB(Math.Min(A.X, B.X) - 6, Math.Min(A.Y, B.Y) - 6,
                                        Math.Max(A.X, B.X) + 6, Math.Max(A.Y, B.Y) + 6); }
    }
}

// No task switching for the overlay or pill. The pill opts into the taskbar separately.
internal class Floating : Form
{
    protected Floating()
    {
        FormBorderStyle = FormBorderStyle.None;
        StartPosition = FormStartPosition.Manual;
        ShowInTaskbar = false;
        TopMost = true;
        AutoScaleMode = AutoScaleMode.None;
    }

    protected override bool ShowWithoutActivation { get { return true; } }
    protected override CreateParams CreateParams
    {
        get
        {
            CreateParams cp = base.CreateParams;
            cp.ExStyle |= 0x08000000 | (ShowInTaskbar ? 0x00040000 : 0x80); // NOACTIVATE + APPWINDOW/TOOLWINDOW
            return cp;
        }
    }

    [DllImport("user32.dll")]
    static extern bool SetWindowPos(IntPtr h, IntPtr order, int x, int y, int cx, int cy, int flags);

    internal void RaiseQuietly()
    {
        if (Visible) SetWindowPos(Handle, new IntPtr(-1), 0, 0, 0, 0, 0x13); // NOACTIVATE | NOMOVE | NOSIZE
    }

    protected override void WndProc(ref Message m)
    {
        if (m.Msg == 0x21) { m.Result = new IntPtr(3); return; } // MA_NOACTIVATE
        base.WndProc(ref m);
    }
}

internal sealed class DrawingSurface : Floating
{
    readonly Action<Point, Point> add;
    readonly Action finish;
    Point? previous;

    internal DrawingSurface(Action<Point, Point> record, Action stop)
    {
        add = record;
        finish = stop;
        BackColor = Color.Black;
        Opacity = 0.005; // Receives mouse input only while the pen is on.
        Cursor = Cursors.Cross;
    }

    protected override void OnMouseDown(MouseEventArgs e)
    {
        if (e.Button != MouseButtons.Left) return;
        Capture = true;
        previous = PointToScreen(e.Location);
        add(previous.Value, previous.Value);
    }
    protected override void OnMouseMove(MouseEventArgs e)
    {
        if (!previous.HasValue || e.Button != MouseButtons.Left) return;
        Point point = PointToScreen(e.Location);
        if (previous.Value != point) add(previous.Value, point);
        previous = point;
    }
    protected override void OnMouseUp(MouseEventArgs e)
    {
        previous = null;
        Capture = false;
        if (e.Button == MouseButtons.Right) finish();
    }
    internal void Stop()
    {
        Capture = false;
        previous = null;
        Hide();
    }
}

// One hit-test-transparent, per-pixel-alpha window for each display with ink.
// Crop to the bounding box of marks instead of repainting a full desktop.
internal sealed class Ink : Floating
{
    readonly Rectangle monitor;
    internal Ink(Rectangle screen)
    {
        monitor = screen;
        Bounds = new Rectangle(screen.Location, new Size(1, 1));
        // WindowFromPoint explicitly skips disabled windows. Only the separate
        // drawing surface can receive clicks, and only while the pen is on.
        Enabled = false;
    }
    protected override CreateParams CreateParams
    {
        get
        {
            var cp = base.CreateParams;
            cp.Style |= 0x08000000; // WS_DISABLED
            cp.ExStyle |= 0x80000 | 0x20; // WS_EX_LAYERED | WS_EX_TRANSPARENT
            return cp;
        }
    }
    [StructLayout(LayoutKind.Sequential, Pack = 1)]
    struct Blend { public byte op, flags, opacity, alpha; }
    [DllImport("user32.dll")] static extern bool UpdateLayeredWindow(IntPtr hwnd, IntPtr dst,
        ref Point at, ref Size size, IntPtr dc, ref Point source, int key, ref Blend blend, int flags);
    [DllImport("gdi32.dll")] static extern IntPtr CreateCompatibleDC(IntPtr dc);
    [DllImport("gdi32.dll")] static extern IntPtr SelectObject(IntPtr dc, IntPtr bitmap);
    [DllImport("gdi32.dll")] static extern bool DeleteObject(IntPtr bitmap);
    [DllImport("gdi32.dll")] static extern bool DeleteDC(IntPtr dc);

    internal void Draw(List<Stroke> samples, double now)
    {
        Rectangle box = Rectangle.Empty;
        foreach (Stroke s in samples)
        {
            var part = Rectangle.Intersect(monitor, s.Bounds);
            if (part.Width > 0 && part.Height > 0) box = box.IsEmpty ? part : Rectangle.Union(box, part);
        }
        if (box.IsEmpty) { Hide(); return; }
        using (var bitmap = new Bitmap(box.Width, box.Height, PixelFormat.Format32bppPArgb))
        {
            using (Graphics g = Graphics.FromImage(bitmap))
            using (var pen = new Pen(Color.Cyan, 4))
            {
                g.SmoothingMode = SmoothingMode.AntiAlias;
                g.TranslateTransform(-box.Left, -box.Top);
                pen.StartCap = pen.EndCap = LineCap.Round;
                foreach (Stroke s in samples)
                {
                    if (!box.IntersectsWith(s.Bounds)) continue;
                    pen.Color = Color.FromArgb(s.Alpha(now), 16, 206, 251);
                    if (s.A == s.B) g.DrawLine(pen, s.A.X, s.A.Y, s.A.X + 1, s.A.Y);
                    else g.DrawLine(pen, s.A, s.B);
                }
            }
            IntPtr dc = CreateCompatibleDC(IntPtr.Zero);
            IntPtr handle = bitmap.GetHbitmap(Color.FromArgb(0));
            IntPtr old = SelectObject(dc, handle);
            try
            {
                var at = box.Location;
                var size = box.Size;
                var origin = Point.Empty;
                var blend = new Blend { opacity = 255, alpha = 1 };
                if (UpdateLayeredWindow(Handle, IntPtr.Zero, ref at, ref size, dc, ref origin, 0, ref blend, 2))
                {
                    if (!Visible) Show();
                }
                else Hide();
            }
            finally { SelectObject(dc, old); DeleteObject(handle); DeleteDC(dc); }
        }
    }
}

internal sealed class PanelWindow : Floating
{
    const int PenKey = 1, EscKey = 2;
    const int WidthUnits = 340, HeightUnits = 54;
    const int StartX = 172, PenX = 244, CloseX = 301;
    static readonly Color Mint = Color.FromArgb(103, 242, 185);
    static readonly Color Cyan = Color.FromArgb(91, 217, 252);
    static readonly Color Slate = Color.FromArgb(183, 195, 220);

    readonly Gate gate;
    readonly ContextMenuStrip menu = new ContextMenuStrip();
    readonly NotifyIcon tray = new NotifyIcon();
    readonly Timer statusTimer = new Timer { Interval = 500 };
    readonly Timer paintTimer = new Timer { Interval = 30 };
    readonly Stopwatch clock = Stopwatch.StartNew();
    readonly List<Stroke> samples = new List<Stroke>();
    readonly List<Ink> layers = new List<Ink>();
    readonly List<DrawingSurface> surfaces = new List<DrawingSurface>();
    readonly Font heading = new Font("Segoe UI", 14, FontStyle.Bold, GraphicsUnit.Pixel);
    readonly Font detail = new Font("Segoe UI", 11, GraphicsUnit.Pixel);
    readonly Font button = new Font("Segoe UI", 12, FontStyle.Bold, GraphicsUnit.Pixel);
    List<Gate.Session> clients = new List<Gate.Session>();
    int seconds = 10;
    bool drawing, enabled, active, quitting, penBound, escBound;
    float scale = 1;
    string caption = "Checking agents";
    Point? drag;

    [DllImport("user32.dll")] static extern bool RegisterHotKey(IntPtr hwnd, int id, uint modifiers, uint key);
    [DllImport("user32.dll")] static extern bool UnregisterHotKey(IntPtr hwnd, int id);
    [DllImport("user32.dll")] static extern uint GetDpiForWindow(IntPtr hwnd);
    [DllImport("user32.dll")] static extern bool DestroyIcon(IntPtr icon);

    internal PanelWindow(Gate storage)
    {
        gate = storage;
        Text = "PointDesk";
        DoubleBuffered = true;
        ShowInTaskbar = true;
        BackColor = Color.FromArgb(20, 26, 42);
        Location = Screen.PrimaryScreen.WorkingArea.Location;
        Icon = MakeIcon();
        // NotifyIcon remains alive while the taskbar panel is hidden.
        tray.Icon = Icon;
        tray.ContextMenuStrip = menu;
        menu.Opening += delegate(object sender, System.ComponentModel.CancelEventArgs e) {
            PopulateMenu();
            e.Cancel = false; // A freshly created dynamic menu initially has no items.
        };
        tray.MouseClick += delegate(object sender, MouseEventArgs e) {
            if (e.Button == MouseButtons.Left) TogglePanel();
        };
        statusTimer.Tick += delegate { RefreshStatus(); };
        paintTimer.Tick += delegate { Redraw(); };
    }

    static Icon MakeIcon()
    {
        using (var b = new Bitmap(32, 32))
        using (var g = Graphics.FromImage(b))
        using (var border = new Pen(Cyan, 4))
        {
            g.SmoothingMode = SmoothingMode.AntiAlias;
            g.FillEllipse(Brushes.MidnightBlue, 0, 0, 31, 31);
            g.DrawEllipse(border, 4, 4, 23, 23);
            g.FillEllipse(Brushes.White, 12, 12, 7, 7);
            IntPtr handle = b.GetHicon();
            try { return (Icon)System.Drawing.Icon.FromHandle(handle).Clone(); }
            finally { DestroyIcon(handle); }
        }
    }

    protected override void OnLoad(EventArgs e)
    {
        base.OnLoad(e);
        ResizePanel(GetDpiForWindow(Handle));
        PlacePanel();
        RefreshStatus();
        statusTimer.Start();
        tray.Visible = true;
        penBound = RegisterHotKey(Handle, PenKey, 0x4003, (uint)Keys.D); // Ctrl + Alt + D, no repeat
        if (!penBound) Warn("Ctrl+Alt+D is in use. Select Pen on the panel.");
    }

    void ResizePanel(uint dpi)
    {
        scale = Math.Max(1f, dpi / 96f);
        ClientSize = new Size((int)(WidthUnits * scale), (int)(HeightUnits * scale));
        using (var shape = Round(0, 0, Width, Height, Height))
            Region = new Region(shape);
    }

    void PlacePanel()
    {
        var area = Screen.PrimaryScreen.WorkingArea;
        Location = new Point(area.Right - Width - 24, area.Top + 24);
    }

    void Warn(string info)
    {
        tray.ShowBalloonTip(3000, "PointDesk", info, ToolTipIcon.Warning);
    }

    void RefreshStatus()
    {
        enabled = gate.Enabled;
        clients = gate.Clients();
        double now = Gate.Now;
        Gate.Session recent = null;
        foreach (var s in clients)
            if (s.lastAt > now - (s.activity == "idle" ? 4 : 20)
                && (recent == null || s.lastAt > recent.lastAt)) recent = s;
        active = enabled && recent != null;
        caption = clients.Count + (clients.Count == 1 ? " agent" : " agents");
        if (!enabled) caption += "  /  off";
        else if (gate.Paused) caption += "  /  input paused";
        else if (active)
        {
            string kind = recent.activity == "idle" ? recent.last : recent.activity;
            caption += "  /  " + (kind == "capture" ? "screen" : kind == "control" ? "control" : "inspect");
        }
        else caption += "  /  ready";
        tray.Text = "PointDesk  -  " + caption;
        Invalidate();
    }

    bool SetAccess(bool allow)
    {
        try { gate.SetEnabled(allow); }
        catch (IOException) { Warn("PointDesk is busy. Access was not changed. Try again."); return false; }
        catch (UnauthorizedAccessException) { Warn("Unable to write the local access switch."); return false; }
        RefreshStatus();
        return true;
    }

    void TogglePanel()
    {
        if (Visible) { EndPen(); Hide(); }
        else { Show(); RaiseQuietly(); }
    }

    void PopulateMenu()
    {
        RefreshStatus();
        while (menu.Items.Count > 0)
        {
            ToolStripItem previous = menu.Items[0];
            menu.Items.RemoveAt(0);
            previous.Dispose();
        }
        menu.Items.Add(Visible ? "Hide panel" : "Show panel", null, delegate { TogglePanel(); });
        menu.Items.Add(enabled ? "Stop agent access" : "Start agent access", null, delegate { SetAccess(!enabled); });
        var peers = new ToolStripMenuItem("Agents (" + clients.Count + ")");
        foreach (var s in clients)
        {
            var item = new ToolStripMenuItem((s.client + "  /  " + s.mode + "  /  " + s.activity).Replace("&", "&&"));
            item.Enabled = false;
            peers.DropDownItems.Add(item);
        }
        peers.Enabled = clients.Count > 0;
        menu.Items.Add(peers);
        menu.Items.Add(new ToolStripSeparator());
        menu.Items.Add(drawing ? "Stop drawing" : "Draw    Ctrl+Alt+D", null, delegate { TogglePen(); });
        menu.Items.Add("Clear marks", null, delegate { ClearMarks(); });
        var duration = new ToolStripMenuItem("Fade after");
        foreach (int n in new[] { 10, 15, 20 })
        {
            int choice = n;
            var item = new ToolStripMenuItem(n + " seconds") { Checked = seconds == n };
            item.Click += delegate { seconds = choice; };
            duration.DropDownItems.Add(item);
        }
        menu.Items.Add(duration);
        menu.Items.Add(new ToolStripSeparator());
        menu.Items.Add("Quit PointDesk", null, delegate {
            if (SetAccess(false)) { quitting = true; Close(); }
        });
    }

    void AddStroke(Point a, Point b)
    {
        if (samples.Count >= 8000) samples.RemoveRange(0, 500);
        samples.Add(new Stroke(a, b, clock.Elapsed.TotalSeconds, seconds));
        paintTimer.Interval = 30;
        paintTimer.Start();
    }

    void Redraw()
    {
        double now = clock.Elapsed.TotalSeconds;
        samples.RemoveAll(s => s.Alpha(now) == 0);
        if (samples.Count == 0) { ClearMarks(); return; }
        foreach (Ink layer in layers) layer.Draw(samples, now);
        if (drawing) RaiseQuietly();
        if (!drawing) paintTimer.Interval = 90;
    }

    void ClearMarks()
    {
        paintTimer.Stop();
        samples.Clear();
        foreach (Ink layer in layers) layer.Hide();
    }

    void TogglePen()
    {
        if (drawing) { EndPen(); return; }
        if (layers.Count == 0)
        {
            foreach (Screen screen in Screen.AllScreens)
            {
                layers.Add(new Ink(screen.Bounds));
                surfaces.Add(new DrawingSurface(AddStroke, EndPen) { Bounds = screen.Bounds });
            }
        }
        escBound = RegisterHotKey(Handle, EscKey, 0x4000, (uint)Keys.Escape);
        if (!escBound) Warn("Escape is in use. Right-click to stop drawing.");
        drawing = true;
        foreach (var surface in surfaces) { surface.Show(); surface.RaiseQuietly(); }
        RaiseQuietly();
        Invalidate();
    }

    void EndPen()
    {
        if (escBound) UnregisterHotKey(Handle, EscKey);
        drawing = escBound = false;
        foreach (var surface in surfaces) surface.Stop();
        Invalidate();
    }

    void DiscardScreens()
    {
        EndPen();
        ClearMarks();
        foreach (var surface in surfaces) surface.Dispose();
        foreach (var layer in layers) layer.Dispose();
        surfaces.Clear();
        layers.Clear();
    }

    protected override void WndProc(ref Message m)
    {
        if (m.Msg == 0x312) // WM_HOTKEY
        {
            if (m.WParam.ToInt32() == PenKey) TogglePen();
            else if (m.WParam.ToInt32() == EscKey) EndPen();
            return;
        }
        base.WndProc(ref m);
        if (m.Msg == 0x2E0) ResizePanel((uint)(m.WParam.ToInt64() & 65535)); // DPI change
        if (m.Msg == 0x7E) { DiscardScreens(); PlacePanel(); } // display layout change
    }

    protected override void OnMouseDown(MouseEventArgs e)
    {
        if (e.Button == MouseButtons.Right)
        {
            if (drawing) EndPen(); else menu.Show(this, e.Location);
            return;
        }
        if (e.Button != MouseButtons.Left) return;
        float x = e.X / scale;
        if (x >= CloseX) { TogglePanel(); return; }
        if (x >= PenX) { TogglePen(); return; }
        if (x >= StartX) { SetAccess(!enabled); return; }
        drag = e.Location;
        Capture = true;
    }

    protected override void OnMouseMove(MouseEventArgs e)
    {
        if (drag.HasValue && e.Button == MouseButtons.Left)
        {
            Point p = PointToScreen(e.Location);
            Location = new Point(p.X - drag.Value.X, p.Y - drag.Value.Y);
        }
        Cursor = e.X < StartX * scale ? Cursors.SizeAll : Cursors.Hand;
    }

    protected override void OnMouseUp(MouseEventArgs e) { drag = null; Capture = false; }

    static GraphicsPath Round(int x, int y, int w, int h, int diameter)
    {
        var path = new GraphicsPath();
        path.AddArc(x, y, diameter, diameter, 180, 90);
        path.AddArc(x + w - diameter, y, diameter, diameter, 270, 90);
        path.AddArc(x + w - diameter, y + h - diameter, diameter, diameter, 0, 90);
        path.AddArc(x, y + h - diameter, diameter, diameter, 90, 90);
        path.CloseFigure();
        return path;
    }

    void DrawButton(Graphics g, string text, Color bg, Color fg, int left, int width)
    {
        using (var shape = Round(left, 10, width, 34, 20))
        using (var fill = new SolidBrush(bg))
        using (var ink = new SolidBrush(fg))
        using (var align = new StringFormat { Alignment = StringAlignment.Center, LineAlignment = StringAlignment.Center })
        {
            g.FillPath(fill, shape);
            g.DrawString(text, button, ink, new RectangleF(left, 9, width, 34), align);
        }
    }

    protected override void OnPaint(PaintEventArgs e)
    {
        var g = e.Graphics;
        g.ScaleTransform(scale, scale);
        g.SmoothingMode = SmoothingMode.AntiAlias;
        g.TextRenderingHint = System.Drawing.Text.TextRenderingHint.ClearTypeGridFit;
        using (var dot = new SolidBrush(!enabled ? Slate : active ? Cyan : Mint))
        using (var label = new SolidBrush(Slate))
        using (var close = new Pen(Slate, 1.7f))
        {
            g.FillEllipse(dot, 17, 22, 10, 10);
            g.DrawString("PointDesk", heading, Brushes.White, 35, 8);
            g.DrawString(drawing ? "Right-click to finish" : caption, detail, label, 35, 27);
            DrawButton(g, enabled ? "Stop" : "Start", enabled ? Color.FromArgb(99, 48, 62) : Mint,
                       enabled ? Color.FromArgb(255, 204, 213) : BackColor, StartX, 65);
            DrawButton(g, drawing ? "Done" : "Pen", drawing ? Cyan : Color.FromArgb(45, 56, 80),
                       drawing ? BackColor : Color.White, PenX, 55);
            g.DrawLine(close, 312, 22, 322, 32);
            g.DrawLine(close, 312, 32, 322, 22);
        }
    }

    protected override void OnFormClosing(FormClosingEventArgs e)
    {
        if (!quitting && e.CloseReason == CloseReason.UserClosing) { e.Cancel = true; EndPen(); Hide(); return; }
        statusTimer.Stop();
        if (penBound) UnregisterHotKey(Handle, PenKey);
        DiscardScreens();
        tray.Visible = false;
        base.OnFormClosing(e);
    }

    protected override void OnFormClosed(FormClosedEventArgs e)
    {
        statusTimer.Dispose();
        paintTimer.Dispose();
        tray.Dispose();
        menu.Dispose();
        heading.Dispose();
        button.Dispose();
        detail.Dispose();
        base.OnFormClosed(e);
    }
}
