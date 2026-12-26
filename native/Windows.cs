// PointDesk Windows bridge. One request per process, on the local interactive desktop.
// Built with the in-box 64-bit .NET Framework compiler. No resident hooks or clipboard.
using System;
using System.Collections.Generic;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Drawing.Imaging;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Web.Script.Serialization;
using System.Windows.Automation;
using System.Windows.Forms;
using Request = System.Collections.Generic.Dictionary<string, object>;

internal static class WindowsBridge
{
    private sealed class Refusal : Exception
    {
        internal Refusal(string message) : base(message) { }
    }

    private static void Require(bool condition, string message)
    {
        if (!condition) throw new Refusal(message);
    }

    private static string Field(Request request, string key)
    {
        object value;
        Require(request.TryGetValue(key, out value) && value is string, "Expected a string field.");
        return (string)value;
    }

    private static int Number(Request request, string key)
    {
        object value;
        Require(request.TryGetValue(key, out value) && value is int, "Expected an integer field.");
        return (int)value;
    }

    [MTAThread]
    private static void Main()
    {
        var utf8 = new UTF8Encoding(false, true);
        var json = new JavaScriptSerializer { MaxJsonLength = 16 * 1024 * 1024, RecursionLimit = 10 };
        string output;
        try
        {
            var reader = new StreamReader(Console.OpenStandardInput(), utf8);
            string line = reader.ReadLine();
            Require(line != null && line.Length <= 32768, "Invalid request size.");
            output = json.Serialize(Execute(json.Deserialize<Request>(line)));
        }
        catch (Refusal e) { output = json.Serialize(new { error = e.Message }); }
        catch (Exception)
        {
            // System exceptions may contain details from the active app or input.
            output = json.Serialize(new { error = "Windows operation failed. Verify the desktop before retrying." });
        }
        using (var writer = new StreamWriter(Console.OpenStandardOutput(), utf8))
            writer.WriteLine(output);
    }

    private static object Execute(Request request)
    {
        string op = Field(request, "op");
        if (op == "test") return Fixture();
        if (op == "status")
            return new { app = Foreground().App, capture = (bool?)null, control = (bool?)null };
        Require(op == "capture" || op == "act", "Unknown operation.");
        // Per-monitor v2. Never mix logical coordinates with physical screenshots.
        Require(SetProcessDpiAwarenessContext(new IntPtr(-4)), "Cannot use physical display coordinates.");
        CheckDesktop();
        var view = new Display();
        if (op == "capture") return Capture(view);
        Act(request, view);
        return new { ok = true };
    }

    private static void CheckDesktop()
    {
        IntPtr desktop = OpenInputDesktop(0, false, 0x0001); // DESKTOP_READOBJECTS
        Require(desktop != IntPtr.Zero, "No interactive desktop.");
        try
        {
            var name = new StringBuilder(256);
            int needed;
            Require(GetUserObjectInformation(desktop, 2, name, name.Capacity * 2, out needed)
                    && name.ToString().Equals("Default", StringComparison.OrdinalIgnoreCase),
                    "Only the normal interactive desktop is supported.");
        }
        finally { CloseDesktop(desktop); }
    }

    private sealed class Display
    {
        internal readonly Rectangle Bounds;
        internal readonly Point Cursor;
        internal readonly string Id;
        internal readonly int Width, Height;

        internal Display()
        {
            Point point;
            Require(GetCursorPos(out point), "Cannot locate pointer.");
            Cursor = point;
            var screen = Screen.FromPoint(point);
            Bounds = screen.Bounds;
            Require(Bounds.Contains(point) && (long)Bounds.Width * Bounds.Height <= 48000000,
                    "The pointer display is unavailable or too large.");
            Id = string.Join(":", screen.DeviceName, Bounds.X, Bounds.Y, Bounds.Width, Bounds.Height);
            double scale = Math.Min(1.0, 1920.0 / Math.Max(Bounds.Width, Bounds.Height));
            Width = Math.Max(1, (int)Math.Round(Bounds.Width * scale));
            Height = Math.Max(1, (int)Math.Round(Bounds.Height * scale));
        }

        internal Point Map(int x, int y)
        {
            Require(x >= 0 && x < Width && y >= 0 && y < Height, "Point outside the captured display.");
            return new Point(Bounds.X + (int)((x + 0.5) * Bounds.Width / Width),
                             Bounds.Y + (int)((y + 0.5) * Bounds.Height / Height));
        }
    }

    private sealed class Window
    {
        internal string App = "unavailable", Target = "unavailable";
        internal IntPtr Handle, Focus;
        internal uint Pid;
        internal Rectangle Bounds;
    }

    private static Window Foreground()
    {
        var w = new Window { Handle = GetForegroundWindow() };
        uint thread = GetWindowThreadProcessId(w.Handle, out w.Pid);
        if (w.Handle == IntPtr.Zero || thread == 0) return w;
        IntPtr process = OpenProcess(0x1000, false, w.Pid); // PROCESS_QUERY_LIMITED_INFORMATION
        if (process == IntPtr.Zero) return w;
        try
        {
            var path = new StringBuilder(32768);
            int length = path.Capacity;
            if (!QueryFullProcessImageName(process, 0, path, ref length)) return w;
            w.App = Path.GetFileName(path.ToString());
        }
        finally { CloseHandle(process); }

        var info = new GuiInfo { size = Marshal.SizeOf(typeof(GuiInfo)) };
        Rect rect;
        if (!GetGUIThreadInfo(thread, ref info) || info.active != w.Handle ||
            !GetWindowRect(w.Handle, out rect)) return w;
        w.Focus = info.focus;
        w.Bounds = Rectangle.FromLTRB(rect.left, rect.top, rect.right, rect.bottom);
        // Moving, resizing, or refocusing the window invalidates the last frame.
        w.Target = string.Join(":", w.Pid, w.Handle, w.Focus, rect.left, rect.top, rect.right, rect.bottom);
        return w;
    }

    private static object Capture(Display view)
    {
        var window = Foreground();
        using (var pixels = new Bitmap(view.Bounds.Width, view.Bounds.Height, PixelFormat.Format32bppRgb))
        using (var jpeg = new Bitmap(view.Width, view.Height, PixelFormat.Format24bppRgb))
        {
            using (var graphics = Graphics.FromImage(pixels))
                graphics.CopyFromScreen(view.Bounds.Location, Point.Empty, view.Bounds.Size);
            using (var graphics = Graphics.FromImage(jpeg))
            {
                graphics.InterpolationMode = InterpolationMode.HighQualityBicubic;
                graphics.DrawImage(pixels, new Rectangle(0, 0, view.Width, view.Height));
            }
            Require(Foreground().Target == window.Target, "Window changed during capture. Request a new frame.");
            return ImageResult(jpeg, window.App, window.Target, view.Id,
                (view.Cursor.X - view.Bounds.X) * view.Width / view.Bounds.Width,
                (view.Cursor.Y - view.Bounds.Y) * view.Height / view.Bounds.Height);
        }
    }

    private static object Fixture()
    {
        // Runs without a window station, including on CI. Does not touch a real display.
        using (var image = new Bitmap(960, 540))
        {
            using (var graphics = Graphics.FromImage(image))
            {
                graphics.SmoothingMode = SmoothingMode.AntiAlias;
                graphics.Clear(Color.FromArgb(20, 28, 46));
                graphics.FillRectangle(Brushes.CornflowerBlue, 80, 55, 160, 160);
                graphics.FillPolygon(Brushes.Orange, new[] { new Point(480, 43), new Point(574, 210), new Point(386, 210) });
                graphics.FillEllipse(Brushes.LimeGreen, 720, 55, 160, 160);
                graphics.FillEllipse(Brushes.Gold, 80, 325, 160, 160);
                graphics.FillRectangle(Brushes.MediumPurple, 400, 325, 160, 160);
                graphics.FillPolygon(Brushes.Tomato, new[] { new Point(800, 313), new Point(894, 480), new Point(706, 480) });
            }
            int i = new Random().Next(6);
            return ImageResult(image, "pointdesk.test", "synthetic", "synthetic",
                               160 + 320 * (i % 3), 135 + 270 * (i / 3));
        }
    }

    private static object ImageResult(Bitmap image, string app, string target, string display, int x, int y)
    {
        using (var g = Graphics.FromImage(image))
        using (var border = new Pen(Color.Black, 8))
        using (var ring = new Pen(Color.Cyan, 4))
        {
            g.SmoothingMode = SmoothingMode.AntiAlias;
            g.DrawEllipse(border, x - 22, y - 22, 44, 44);
            g.DrawEllipse(ring, x - 22, y - 22, 44, 44);
        }
        using (var buffer = new MemoryStream())
        {
            image.Save(buffer, ImageFormat.Jpeg);
            return new { app, target, display, width = image.Width, height = image.Height,
                         x, y, mime = "image/jpeg", data = Convert.ToBase64String(buffer.ToArray()) };
        }
    }

    private static void CheckUnprivileged(uint pid)
    {
        IntPtr process = OpenProcess(0x1000, false, pid);
        Require(process != IntPtr.Zero, "Cannot verify process.");
        IntPtr token = IntPtr.Zero;
        try
        {
            int elevated, size;
            Require(OpenProcessToken(process, 8, out token) && // TOKEN_QUERY
                    GetTokenInformation(token, 20, out elevated, 4, out size) && elevated == 0,
                    "Control requires a non-elevated helper and application.");
        }
        finally
        {
            if (token != IntPtr.Zero) CloseHandle(token);
            CloseHandle(process);
        }
    }

    private static void CheckIdle()
    {
        foreach (int key in new[] { 1, 2, 4, 5, 6, 16, 17, 18, 91, 92 })
            Require((GetAsyncKeyState(key) & 0x8000) == 0, "Mouse button or shortcut modifier held.");
    }

    private static void CheckWindow(Window w, Request request, Display view, Point? point)
    {
        Require(w.Target != "unavailable" && w.Target == Field(request, "target") &&
                w.Bounds.IntersectsWith(view.Bounds) &&
                String.Equals(w.App, Field(request, "app"), StringComparison.OrdinalIgnoreCase),
                "Active window or focus changed. Request another frame.");
        string[] excluded = { "consent.exe", "credentialuibroker.exe", "logonui.exe", "winlogon.exe",
            "lockapp.exe", "smartscreen.exe", "sechealthui.exe", "securityhealthsystray.exe",
            "systemsettings.exe", "credentialenrollmentmanager.exe", "useraccountcontrolsettings.exe" };
        Require(!Array.Exists(excluded, name => String.Equals(name, w.App, StringComparison.OrdinalIgnoreCase)),
                "Cannot control Windows security or settings.");
        if (point.HasValue)
            Require(GetAncestor(WindowFromPoint(point.Value), 2) == w.Handle, "Point outside the active window.");
        else
            Require(w.Focus != IntPtr.Zero && GetAncestor(w.Focus, 2) == w.Handle,
                    "Keyboard focus is outside the active window.");
        CheckIdle();
    }

    private static void CheckSensitiveControls(Window w, Point? point, bool typing)
    {
        var root = AutomationElement.FromHandle(w.Handle);
        var password = new PropertyCondition(AutomationElement.IsPasswordProperty, true);
        Require(root != null && root.FindFirst(TreeScope.Subtree, password) == null,
                "Cannot control a window with password fields.");
        var element = point.HasValue
            ? AutomationElement.FromPoint(new System.Windows.Point(point.Value.X, point.Value.Y))
            : AutomationElement.FocusedElement;
        Require(element != null && !element.Current.IsPassword, "Cannot verify a non-password control.");
        if (typing)
        {
            ControlType type = element.Current.ControlType;
            Require(element.Current.HasKeyboardFocus && element.Current.IsEnabled &&
                    (type == ControlType.Edit || type == ControlType.Document || type == ControlType.ComboBox),
                    "Focus an editable field before typing.");
            object value;
            if (element.TryGetCurrentPattern(ValuePattern.Pattern, out value))
                Require(!((ValuePattern)value).Current.IsReadOnly, "The focused field is read-only.");
        }
        int pid = element.Current.ProcessId;
        Require(pid > 0, "Cannot identify target control.");
        if (pid != w.Pid) CheckUnprivileged((uint)pid);
    }

    private static void Act(Request request, Display view)
    {
        Require(Field(request, "display") == view.Id && Number(request, "width") == view.Width &&
                Number(request, "height") == view.Height, "Display changed. Request another frame.");
        var inputs = new List<Input>();
        Point? point = null;
        switch (Field(request, "action"))
        {
            case "click":
            case "scroll":
                point = view.Map(Number(request, "x"), Number(request, "y"));
                PointerInput(request, point.Value, inputs);
                break;
            case "type":
                string text = Field(request, "text");
                Require(text.Length > 0 && text.Length <= 512, "Invalid text length.");
                new UTF8Encoding(false, true).GetByteCount(text); // Reject unpaired surrogate units.
                foreach (char c in text)
                {
                    Require(!Char.IsControl(c) && c != '\u2028' && c != '\u2029',
                            "Use a key action for control characters.");
                    KeyInput(inputs, 0, c, 4); // KEYEVENTF_UNICODE
                }
                break;
            case "key":
                var codes = new Dictionary<string, ushort> { {"enter",13}, {"escape",27}, {"tab",9},
                    {"backspace",8}, {"up",38}, {"down",40}, {"left",37}, {"right",39} };
                ushort code;
                Require(codes.TryGetValue(Field(request, "key"), out code), "Unsupported key.");
                KeyInput(inputs, code, 0, code >= 37 ? 1u : 0u); // Extended arrow keys
                break;
            default: throw new Refusal("Unsupported action.");
        }

        Window window = Foreground();
        CheckWindow(window, request, view, point);
        CheckUnprivileged(GetCurrentProcessId());
        CheckUnprivileged(window.Pid);
        CheckSensitiveControls(window, point, Field(request, "action") == "type");
        // Accessibility providers can be slow. Check again immediately before the single batch.
        CheckDesktop();
        var final = new Display();
        Require(view.Id == final.Id && view.Cursor == final.Cursor, "Pointer moved. Input cancelled.");
        CheckWindow(Foreground(), request, final, point);
        Require(SendInput((uint)inputs.Count, inputs.ToArray(), Marshal.SizeOf(typeof(Input))) == inputs.Count,
                "Windows did not send all input. Inspect the screen before retrying.");
    }

    private static void PointerInput(Request request, Point point, List<Input> inputs)
    {
        // Center of the requested pixel, relative to the entire virtual Windows desktop.
        Rectangle bounds = SystemInformation.VirtualScreen;
        Require(bounds.Contains(point) && bounds.Width <= 65536 && bounds.Height <= 65536,
                "Unsupported virtual desktop geometry.");
        var move = new Input();
        move.mouse.dx = (int)((point.X - bounds.Left + 0.5) * 65536 / bounds.Width);
        move.mouse.dy = (int)((point.Y - bounds.Top + 0.5) * 65536 / bounds.Height);
        move.mouse.flags = 0x8000 | 0x4000 | 1; // ABSOLUTE | VIRTUALDESK | MOVE
        inputs.Add(move);
        var action = new Input();
        if (Field(request, "action") == "scroll")
        {
            int lines = Number(request, "lines");
            Require(lines != 0 && lines >= -20 && lines <= 20, "Invalid wheel amount.");
            action.mouse.flags = 0x0800; // WHEEL
            action.mouse.data = -120 * lines;
            inputs.Add(action);
            return;
        }
        string button = Field(request, "button");
        Require(button == "left" || button == "right", "Unsupported button.");
        action.mouse.flags = button == "left" ? 2u : 8u;
        inputs.Add(action);
        action.mouse.flags <<= 1; // button up
        inputs.Add(action);
    }

    private static void KeyInput(List<Input> inputs, ushort key, ushort scan, uint flags)
    {
        var action = new Input { type = 1 };
        action.keyboard.key = key;
        action.keyboard.scan = scan;
        action.keyboard.flags = flags;
        inputs.Add(action);
        action.keyboard.flags |= 2; // KEYEVENTF_KEYUP
        inputs.Add(action);
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct Rect { public int left, top, right, bottom; }

    [StructLayout(LayoutKind.Sequential)]
    private struct GuiInfo
    {
        public int size, flags;
        public IntPtr active, focus, capture, menu, move, caret;
        public Rect caretRect;
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct MouseInput
    {
        public int dx, dy, data;
        public uint flags, time;
        public UIntPtr extra;
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct KeyboardInput
    {
        public ushort key, scan;
        public uint flags, time;
        public UIntPtr extra;
    }

    // This package builds x64 only. INPUT's union starts after 4 bytes of padding.
    [StructLayout(LayoutKind.Explicit, Size = 40)]
    private struct Input
    {
        [FieldOffset(0)] public uint type;
        [FieldOffset(8)] public MouseInput mouse;
        [FieldOffset(8)] public KeyboardInput keyboard;
    }

    [DllImport("user32.dll")] static extern bool SetProcessDpiAwarenessContext(IntPtr context);
    [DllImport("user32.dll")] static extern bool GetCursorPos(out Point point);
    [DllImport("user32.dll")] static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr hwnd, out uint pid);
    [DllImport("user32.dll")] static extern bool GetGUIThreadInfo(uint thread, ref GuiInfo info);
    [DllImport("user32.dll")] static extern bool GetWindowRect(IntPtr hwnd, out Rect rect);
    [DllImport("user32.dll")] static extern IntPtr WindowFromPoint(Point point);
    [DllImport("user32.dll")] static extern IntPtr GetAncestor(IntPtr hwnd, uint flags);
    [DllImport("user32.dll")] static extern short GetAsyncKeyState(int key);
    [DllImport("user32.dll")] static extern uint SendInput(uint count, Input[] inputs, int size);
    [DllImport("user32.dll")] static extern IntPtr OpenInputDesktop(uint flags, bool inherit, uint access);
    [DllImport("user32.dll")] static extern bool CloseDesktop(IntPtr desktop);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    static extern bool GetUserObjectInformation(IntPtr obj, int index, StringBuilder name, int size, out int needed);
    [DllImport("kernel32.dll")] static extern uint GetCurrentProcessId();
    [DllImport("kernel32.dll")] static extern IntPtr OpenProcess(uint access, bool inherit, uint pid);
    [DllImport("kernel32.dll")] static extern bool CloseHandle(IntPtr handle);
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode)]
    static extern bool QueryFullProcessImageName(IntPtr process, uint flags, StringBuilder path, ref int length);
    [DllImport("advapi32.dll")] static extern bool OpenProcessToken(IntPtr process, uint access, out IntPtr token);
    [DllImport("advapi32.dll")] static extern bool GetTokenInformation(IntPtr token, int kind, out int value, int size, out int length);
}
