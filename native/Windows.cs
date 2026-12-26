// PointDesk Windows bridge. One request per process, on the local interactive desktop.
// Built with the in-box 64-bit .NET Framework compiler. No resident hooks.
using Microsoft.Win32;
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
        Require(op == "capture" || op == "act" || op == "workspace", "Unknown operation.");
        // Per-monitor v2. Never mix logical coordinates with physical screenshots.
        Require(SetProcessDpiAwarenessContext(new IntPtr(-4)), "Cannot use physical display coordinates.");
        CheckDesktop();
        if (op == "workspace") return Workspace(request);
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
        internal string Id;
        internal IntPtr Handle, Focus;
        internal uint Pid, Thread;
        internal Rectangle Bounds;
    }

    private static Window Identify(IntPtr handle)
    {
        var w = new Window { Handle = handle };
        w.Thread = GetWindowThreadProcessId(w.Handle, out w.Pid);
        if (w.Handle == IntPtr.Zero || w.Thread == 0) return w;
        IntPtr process = OpenProcess(0x1000, false, w.Pid); // PROCESS_QUERY_LIMITED_INFORMATION
        if (process == IntPtr.Zero) return w;
        try
        {
            var path = new StringBuilder(32768);
            int length = path.Capacity;
            long creation, exitTime, kernel, user;
            if (!QueryFullProcessImageName(process, 0, path, ref length) ||
                !GetProcessTimes(process, out creation, out exitTime, out kernel, out user)) return w;
            w.App = Path.GetFileName(path.ToString());
            w.Id = string.Format("{0:x}-{1:x}-{2:x}", creation, w.Pid, handle.ToInt64());
        }
        finally { CloseHandle(process); }
        return w;
    }

    private static Window Foreground()
    {
        var w = Identify(GetForegroundWindow());
        if (w.Id == null) return w;
        var info = new GuiInfo { size = Marshal.SizeOf(typeof(GuiInfo)) };
        Rect rect;
        if (!GetGUIThreadInfo(w.Thread, ref info) || info.active != w.Handle ||
            !GetWindowRect(w.Handle, out rect)) return w;
        w.Focus = info.focus;
        w.Bounds = Rectangle.FromLTRB(rect.left, rect.top, rect.right, rect.bottom);
        // Moving, resizing, or refocusing the window invalidates the last frame.
        w.Target = string.Join(":", w.Id, w.Focus, rect.left, rect.top, rect.right, rect.bottom);
        return w;
    }

    private static void CaptureDesktop(Graphics graphics, Rectangle area)
    {
        // Include visible layered windows such as PointDesk ink. Use GDI directly
        // because Framework Graphics.CopyFromScreen rejects some combined flags.
        const uint sourceCopy = 0x00CC0020, captureBlt = 0x40000000;
        IntPtr screen = GetDC(IntPtr.Zero);
        Require(screen != IntPtr.Zero, "Cannot open the interactive display.");
        try
        {
            IntPtr image = graphics.GetHdc();
            try
            {
                Require(BitBlt(image, 0, 0, area.Width, area.Height, screen,
                               area.Left, area.Top, sourceCopy | captureBlt), "Display capture failed.");
            }
            finally { graphics.ReleaseHdc(image); }
        }
        finally { ReleaseDC(IntPtr.Zero, screen); }
    }

    private static object Capture(Display view)
    {
        var window = Foreground();
        using (var pixels = new Bitmap(view.Bounds.Width, view.Bounds.Height, PixelFormat.Format32bppRgb))
        using (var jpeg = new Bitmap(view.Width, view.Height, PixelFormat.Format24bppRgb))
        {
            using (var graphics = Graphics.FromImage(pixels))
                CaptureDesktop(graphics, view.Bounds);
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

    private static readonly HashSet<string> AuthenticationHosts = new HashSet<string>(StringComparer.OrdinalIgnoreCase)
    {
        "consent.exe", "credentialuibroker.exe", "logonui.exe", "winlogon.exe", "lockapp.exe",
        "smartscreen.exe", "credentialenrollmentmanager.exe", "accountscontrolhost.exe",
        "credentialdialogbroker.exe"
    };

    private static void CheckWindow(Window w, Request request, Display view, Point? point)
    {
        Require(w.Target != "unavailable" && w.Target == Field(request, "target") &&
                w.Bounds.IntersectsWith(view.Bounds) &&
                String.Equals(w.App, Field(request, "app"), StringComparison.OrdinalIgnoreCase),
                "Active window or focus changed. Request another frame.");
        Require(!AuthenticationHosts.Contains(w.App), "This is a Windows authentication surface.");
        // Ink windows are disabled and click-through at their source. Never skip
        // an overlapping application or the active drawing surface here.
        if (point.HasValue)
            Require(GetAncestor(WindowFromPoint(point.Value), 2) == w.Handle, "Point outside the active window.");
        else
            Require(w.Focus != IntPtr.Zero && GetAncestor(w.Focus, 2) == w.Handle,
                    "Keyboard focus is outside the active window.");
        CheckIdle();
    }

    private static AutomationElement WindowRoot(Window w)
    {
        var root = AutomationElement.FromHandle(w.Handle);
        // Check the target control below. An unrelated sign-in field on a
        // browser page should not disable navigation or window management.
        Require(root != null && root.Current.ProcessId == w.Pid, "Window owner changed.");
        return root;
    }

    private static void CheckSensitiveControls(Window w, Point? point, bool typing)
    {
        WindowRoot(w);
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

    private static string PlainText(Request request)
    {
        string text = Field(request, "text");
        Require(text.Length > 0 && text.Length <= 512, "Invalid text length.");
        new UTF8Encoding(false, true).GetByteCount(text); // Reject unpaired surrogate units.
        foreach (char c in text)
            Require(!Char.IsControl(c) && c != '\u2028' && c != '\u2029',
                    "Use a key action for control characters.");
        return text;
    }

    // Workspace calls use a stable top-level window identity, independent of a
    // screenshot. They never synthesize mouse or keyboard events.
    private static bool OrdinaryWindow(IntPtr hwnd)
    {
        int cloaked;
        return IsWindowVisible(hwnd) && GetWindow(hwnd, 4) == IntPtr.Zero && // GW_OWNER
            hwnd != GetShellWindow() && (GetWindowLongPtr(hwnd, -20).ToInt64() & 0x08000080L) == 0 &&
            DwmGetWindowAttribute(hwnd, 14, out cloaked, 4) == 0 && cloaked == 0;
    }

    private static List<Window> RunningWindows()
    {
        var handles = new List<IntPtr>();
        Require(EnumWindows(delegate(IntPtr hwnd, IntPtr unused)
        {
            if (OrdinaryWindow(hwnd)) handles.Add(hwnd);
            return true;
        }, IntPtr.Zero), "Could not enumerate windows.");
        var windows = new List<Window>();
        foreach (IntPtr hwnd in handles)
        {
            Window w = Identify(hwnd);
            if (w.Id != null && !AuthenticationHosts.Contains(w.App)) windows.Add(w);
        }
        return windows;
    }

    private static void Recheck(Window w)
    {
        CheckDesktop();
        var current = Identify(w.Handle);
        Require(current.Id == w.Id && current.App == w.App && OrdinaryWindow(w.Handle)
                && IsWindowEnabled(w.Handle), "The window closed, changed, or has a blocking dialog.");
        CheckUnprivileged(w.Pid);
        CheckIdle();
    }

    private static object Workspace(Request request)
    {
        string action = Field(request, "action");
        var windows = RunningWindows();
        if (action == "list")
        {
            var names = new SortedSet<string>(InstalledApps().Keys, StringComparer.OrdinalIgnoreCase);
            foreach (Window w in windows) names.Add(w.App);
            var apps = new List<object>();
            IntPtr front = GetForegroundWindow();
            foreach (string item in names)
            {
                var active = windows.FindAll(w => String.Equals(w.App, item, StringComparison.OrdinalIgnoreCase));
                apps.Add(new { app = item, name = Path.GetFileNameWithoutExtension(item),
                               running = active.Count > 0, front = active.Exists(w => w.Handle == front) });
            }
            return new { apps };
        }
        string app = Field(request, "app");
        Require(app.Length <= 191 && app.EndsWith(".exe", StringComparison.OrdinalIgnoreCase) &&
                Path.GetFileName(app) == app && !AuthenticationHosts.Contains(app),
                "Use an unprotected application executable name.");
        CheckUnprivileged(GetCurrentProcessId());
        windows.RemoveAll(w => !String.Equals(app, w.App, StringComparison.OrdinalIgnoreCase));
        if (action == "launch")
        {
            object flag;
            bool provided = request.TryGetValue("background", out flag);
            Require(!provided || flag is bool, "Expected a background flag.");
            if (windows.Count > 0) return new { ok = true, already_running = true };
            return Launch(app, !provided || (bool)flag);
        }
        Require(windows.Count > 0, "No accessible window for this application.");
        if (action == "windows")
        {
            var result = new List<object>();
            foreach (Window w in windows)
            {
                CheckUnprivileged(w.Pid);
                var title = new StringBuilder(513);
                GetWindowText(w.Handle, title, title.Capacity);
                Require(Identify(w.Handle).Id == w.Id, "Window changed during enumeration.");
                result.Add(new { id = w.Id, title = title.ToString(), minimized = IsIconic(w.Handle) });
            }
            return new { windows = result };
        }
        if (action == "quit")
        {
            Require(!request.ContainsKey("window") && windows.TrueForAll(w => w.Pid == windows[0].Pid),
                    "Multiple instances or a selected window. Close a specific window instead.");
            // Let the application process each close normally, including save prompts.
            foreach (Window w in windows) { Recheck(w); WindowRoot(w); }
            foreach (Window w in windows) RequestClose(w);
            return new { ok = true, requested = true };
        }

        Require(action == "activate" || request.ContainsKey("window"), "An exact window ID is required.");
        if (request.ContainsKey("window"))
        {
            string id = Field(request, "window");
            windows.RemoveAll(w => w.Id != id);
        }
        Require(windows.Count == 1, "Select exactly one window from a fresh window list.");
        Window selected = windows[0];
        Recheck(selected);
        AutomationElement root = WindowRoot(selected);
        if (action == "controls" || action == "press" || action == "set_text")
            return Controls(request, selected, root, action);
        Recheck(selected);
        switch (action)
        {
            case "activate":
                if (IsIconic(selected.Handle))
                    Require(ShowWindowAsync(selected.Handle, 9), "Restore request failed.");
                Require(SetForegroundWindow(selected.Handle), "Windows declined foreground activation.");
                break;
            case "minimize":
            case "restore":
                // SW_SHOWMINNOACTIVE and SW_SHOWNOACTIVATE request no focus change.
                Require(ShowWindowAsync(selected.Handle, action == "minimize" ? 7 : 4),
                        "Windows declined the window request.");
                break;
            case "close": RequestClose(selected); break;
            default: throw new Refusal("Unsupported workspace action.");
        }
        return new { ok = true, requested = true };
    }

    private static void RequestClose(Window w)
    {
        Recheck(w);
        Require(PostMessage(w.Handle, 0x0010, IntPtr.Zero, IntPtr.Zero), "Close request failed."); // WM_CLOSE
    }

    private static object Controls(Request request, Window w, AutomationElement root, string action)
    {
        var query = new OrCondition(
            new PropertyCondition(AutomationElement.ControlTypeProperty, ControlType.Button),
            new PropertyCondition(AutomationElement.ControlTypeProperty, ControlType.Edit),
            new PropertyCondition(AutomationElement.ControlTypeProperty, ControlType.ComboBox));
        string wanted = action == "controls" ? null : Field(request, "label");
        var controls = new List<object>();
        AutomationElement selected = null;
        foreach (AutomationElement item in root.FindAll(TreeScope.Descendants, query))
        {
            if (item.Current.IsPassword || item.Current.ProcessId != w.Pid) continue;
            bool button = item.Current.ControlType == ControlType.Button;
            // Name is the accessible label. Do not retrieve ValuePattern.Value or TextPattern.
            var label = item.Current.Name;
            if (String.IsNullOrWhiteSpace(label) || label.Length > 200) continue;
            if (wanted == null)
            {
                if (controls.Count < 200)
                    controls.Add(new { label, role = button ? "button" : "field", enabled = item.Current.IsEnabled });
                else return new { controls, truncated = true };
            }
            else if (label == wanted && button == (action == "press"))
            {
                Require(selected == null, "Multiple controls have that label. No action taken.");
                selected = item;
            }
        }
        if (wanted == null) return new { controls, truncated = false };
        Require(selected != null && selected.Current.IsEnabled && !selected.Current.IsPassword,
                "No enabled control with that exact label.");
        bool invoke = action == "press";
        object pattern;
        Require(selected.TryGetCurrentPattern(invoke ? InvokePattern.Pattern : ValuePattern.Pattern, out pattern),
                "No accessible action is available for this control.");
        string value = invoke ? null : PlainText(request);
        if (!invoke) Require(!((ValuePattern)pattern).Current.IsReadOnly, "The selected field is read-only.");
        WindowRoot(w);
        Require(!selected.Current.IsPassword && selected.Current.Name == wanted && selected.Current.ProcessId == w.Pid,
                "The selected control changed.");
        Recheck(w);
        if (invoke) ((InvokePattern)pattern).Invoke();
        else ((ValuePattern)pattern).SetValue(value);
        return new { ok = true, requested = true };
    }

    // Resolve only machine installations. Ignore per-user registrations, paths
    // with arguments, non-GUI executables, and competing registrations.
    private static Dictionary<string, string> InstalledApps()
    {
        var apps = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
        var ambiguous = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        foreach (string program in new[] { "notepad.exe", "calc.exe", "mspaint.exe" })
        {
            string path = Path.Combine(Environment.SystemDirectory, program);
            if (File.Exists(path)) apps.Add(program, path);
        }
        string[] folders = { Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles),
                             Environment.GetFolderPath(Environment.SpecialFolder.ProgramFilesX86) };
        foreach (var view in new[] { RegistryView.Registry64, RegistryView.Registry32 })
        using (var machine = RegistryKey.OpenBaseKey(RegistryHive.LocalMachine, view))
        using (var paths = machine.OpenSubKey(@"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths"))
        {
            if (paths == null) continue;
            foreach (string app in paths.GetSubKeyNames())
            {
                if (!app.EndsWith(".exe", StringComparison.OrdinalIgnoreCase) ||
                        AuthenticationHosts.Contains(app) || ambiguous.Contains(app)) continue;
                try
                {
                    string path;
                    using (var key = paths.OpenSubKey(app))
                    {
                        if (key == null) continue;
                        path = key.GetValue(null, null, RegistryValueOptions.DoNotExpandEnvironmentNames) as string;
                    }
                    if (String.IsNullOrWhiteSpace(path)) continue;
                    path = path.Trim('"');
                    if (!Array.Exists(folders, folder => folder.Length > 0 &&
                          path.StartsWith(folder + @"\", StringComparison.OrdinalIgnoreCase)) ||
                          Path.GetFullPath(path) != path ||
                          !String.Equals(Path.GetFileName(path), app, StringComparison.OrdinalIgnoreCase) ||
                          !IsGuiProgram(path)) continue;
                    string found;
                    if (apps.TryGetValue(app, out found) && !String.Equals(found, path, StringComparison.OrdinalIgnoreCase))
                    {
                        ambiguous.Add(app);
                        apps.Remove(app);
                    }
                    else apps[app] = path;
                }
                catch (IOException) { }
                catch (ArgumentException) { }
                catch (NotSupportedException) { }
                catch (UnauthorizedAccessException) { }
                catch (System.Security.SecurityException) { }
            }
        }
        return apps;
    }

    private static bool IsGuiProgram(string path)
    {
        // Verify that this is a regular, non-redirected Windows GUI image.
        for (string part = path; part != null; part = Path.GetDirectoryName(part))
            if ((File.GetAttributes(part) & FileAttributes.ReparsePoint) != 0) return false;
        using (var reader = new BinaryReader(File.OpenRead(path)))
        {
            if (reader.ReadUInt16() != 0x5a4d) return false; // MZ
            reader.BaseStream.Position = 0x3c;
            uint header = reader.ReadUInt32();
            reader.BaseStream.Position = header;
            if (reader.ReadUInt32() != 0x4550) return false; // PE
            reader.BaseStream.Position = (long)header + 24 + 68;
            return reader.ReadUInt16() == 2; // IMAGE_SUBSYSTEM_WINDOWS_GUI
        }
    }

    private static object Launch(string app, bool background)
    {
        string path;
        Require(InstalledApps().TryGetValue(app, out path), "No unique, trusted GUI installation found.");
        var info = new StartupInfo { size = Marshal.SizeOf(typeof(StartupInfo)), flags = 1,
            show = (short)(background ? 7 : 1) }; // STARTF_USESHOWWINDOW
        ProcessInfo created;
        CheckDesktop();
        CheckIdle();
        Require(CreateProcess(path, null, IntPtr.Zero, IntPtr.Zero, false, 0, IntPtr.Zero,
                              Path.GetDirectoryName(path), ref info, out created), "Windows declined the launch.");
        try
        {
            // Some applications redirect to an existing process or manage their own windows.
            // Never issue window commands to a different process as a fallback.
            if (background)
            {
                WaitForInputIdle(created.process, 1200);
                foreach (Window w in RunningWindows())
                    if (w.Pid == created.pid && String.Equals(w.App, app, StringComparison.OrdinalIgnoreCase)
                            && !IsIconic(w.Handle))
                    {
                        Recheck(w);
                        ShowWindowAsync(w.Handle, 7);
                    }
            }
        }
        finally { CloseHandle(created.thread); CloseHandle(created.process); }
        return new { ok = true, requested = true, background_requested = background };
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
                foreach (char c in PlainText(request))
                    KeyInput(inputs, 0, c, 4); // KEYEVENTF_UNICODE
                break;
            case "shortcut":
                var shortcuts = new Dictionary<string, ushort> {
                    {"copy",'C'}, {"paste",'V'}, {"cut",'X'}, {"select_all",'A'}, {"undo",'Z'}, {"redo",'Y'},
                    {"find",'F'}, {"save",'S'}, {"new_window",'N'}, {"new_tab",'T'}, {"close_tab",'W'},
                    {"address_bar",'L'}, {"reload",'R'}, {"zoom_in",0xBB}, {"zoom_out",0xBD}
                };
                ushort shortcut;
                Require(shortcuts.TryGetValue(Field(request, "key"), out shortcut), "Unsupported shortcut.");
                var ctrl = new Input { type = 1 };
                ctrl.keyboard.key = 0x11;
                inputs.Add(ctrl);
                KeyInput(inputs, shortcut, 0, 0);
                ctrl.keyboard.flags = 2;
                inputs.Add(ctrl);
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
        int count = request.ContainsKey("count") ? Number(request, "count") : 1;
        Require(count == 1 || count == 2, "Expected one or two clicks.");
        for (int i = 0; i < count; i++)
        {
            action.mouse.flags = button == "left" ? 2u : 8u;
            inputs.Add(action);
            action.mouse.flags <<= 1; // button up
            inputs.Add(action);
        }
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
    private struct StartupInfo
    {
        public int size;
        public IntPtr reserved, desktop, title;
        public int x, y, width, height, columns, rows, attributes, flags;
        public short show, reservedSize;
        public IntPtr reservedData, input, output, error;
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct ProcessInfo
    {
        public IntPtr process, thread;
        public uint pid, tid;
    }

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
    [DllImport("user32.dll")] static extern IntPtr GetDC(IntPtr window);
    [DllImport("user32.dll")] static extern int ReleaseDC(IntPtr window, IntPtr device);
    [DllImport("gdi32.dll")]
    static extern bool BitBlt(IntPtr dest, int x, int y, int width, int height,
                              IntPtr source, int sourceX, int sourceY, uint operation);
    [DllImport("user32.dll")] static extern bool GetCursorPos(out Point point);
    [DllImport("user32.dll")] static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr hwnd, out uint pid);
    [DllImport("user32.dll")] static extern bool GetGUIThreadInfo(uint thread, ref GuiInfo info);
    [DllImport("user32.dll")] static extern bool GetWindowRect(IntPtr hwnd, out Rect rect);
    private delegate bool WindowCallback(IntPtr window, IntPtr unused);
    [DllImport("user32.dll")] static extern bool EnumWindows(WindowCallback callback, IntPtr arg);
    [DllImport("user32.dll")] static extern IntPtr GetWindow(IntPtr window, uint command);
    [DllImport("user32.dll")] static extern IntPtr GetShellWindow();
    [DllImport("user32.dll", EntryPoint = "GetWindowLongPtrW")]
    static extern IntPtr GetWindowLongPtr(IntPtr window, int index);
    [DllImport("dwmapi.dll")] static extern int DwmGetWindowAttribute(IntPtr window, int attr, out int value, int size);
    [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr window);
    [DllImport("user32.dll")] static extern bool IsWindowEnabled(IntPtr window);
    [DllImport("user32.dll")] static extern bool IsIconic(IntPtr window);
    [DllImport("user32.dll")] static extern bool ShowWindowAsync(IntPtr window, int command);
    [DllImport("user32.dll")] static extern bool SetForegroundWindow(IntPtr window);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    static extern bool PostMessage(IntPtr window, uint message, IntPtr wParam, IntPtr lParam);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    static extern int GetWindowText(IntPtr window, StringBuilder text, int size);
    [DllImport("user32.dll")] static extern uint WaitForInputIdle(IntPtr process, uint timeout);
    [DllImport("user32.dll")] static extern IntPtr WindowFromPoint(Point point);
    [DllImport("user32.dll")] static extern IntPtr GetAncestor(IntPtr hwnd, uint flags);
    [DllImport("user32.dll")] static extern short GetAsyncKeyState(int key);
    [DllImport("user32.dll")] static extern uint SendInput(uint count, Input[] inputs, int size);
    [DllImport("user32.dll")] static extern IntPtr OpenInputDesktop(uint flags, bool inherit, uint access);
    [DllImport("user32.dll")] static extern bool CloseDesktop(IntPtr desktop);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    static extern bool GetUserObjectInformation(IntPtr obj, int index, StringBuilder name, int size, out int needed);
    [DllImport("kernel32.dll")] static extern uint GetCurrentProcessId();
    [DllImport("kernel32.dll")]
    static extern bool GetProcessTimes(IntPtr process, out long creation, out long exit, out long kernel, out long user);
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode)]
    static extern bool CreateProcess(string application, StringBuilder command, IntPtr processAttributes,
        IntPtr threadAttributes, bool inherit, uint flags, IntPtr env, string workingDirectory,
        ref StartupInfo startup, out ProcessInfo created);
    [DllImport("kernel32.dll")] static extern IntPtr OpenProcess(uint access, bool inherit, uint pid);
    [DllImport("kernel32.dll")] static extern bool CloseHandle(IntPtr handle);
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode)]
    static extern bool QueryFullProcessImageName(IntPtr process, uint flags, StringBuilder path, ref int length);
    [DllImport("advapi32.dll")] static extern bool OpenProcessToken(IntPtr process, uint access, out IntPtr token);
    [DllImport("advapi32.dll")] static extern bool GetTokenInformation(IntPtr token, int kind, out int value, int size, out int length);
}
