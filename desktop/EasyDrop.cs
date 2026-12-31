// EasyDrop 悬浮球 + 资源管理器右键发送（C# 5 / .NET Framework 4.x，用系统自带 csc 编译，见 build.ps1）
//   EasyDrop.exe                      常驻悬浮球（单实例），同时看管电脑接收程序 receiver.py
//   EasyDrop.exe send phone|ipad 路径  资源管理器右键菜单调用；转交给常驻实例合并发送
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Drawing.Imaging;
using System.Drawing.Text;
using System.IO;
using System.IO.Compression;
using System.IO.Pipes;
using System.Linq;
using System.Net;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Forms;
using Microsoft.Win32;

class Item {
    public bool Temporary;
    public void Cleanup() {
        if (!Temporary) return;
        try { File.Delete(Path); Directory.Delete(System.IO.Path.GetDirectoryName(Path), false); } catch (IOException) {} catch (UnauthorizedAccessException) {}
    }
    public string Path;      // 本地文件
    public string Name;      // 上传文件名
    public byte[] Data;      // 内存数据（图片）
    public string Text;      // 文字（走 text 字段）
}

class Payload {
    public List<string> Files = new List<string>();
    public byte[] Png;
    public Size ImageSize;
    public string Text;
    public bool Sensitive;
    public bool Empty { get { return Files.Count == 0 && Png == null && string.IsNullOrEmpty(Text); } }

    public string Describe() {
        if (Files.Count > 0) {
            string first = System.IO.Path.GetFileName(Files[0].TrimEnd('\\'));
            return Files.Count == 1 ? "文件：" + Short(first, 26) : Files.Count + " 个文件：" + Short(first, 18) + " 等";
        }
        if (Png != null) return "图片 " + ImageSize.Width + "×" + ImageSize.Height;
        if (!string.IsNullOrEmpty(Text)) return Sensitive ? "文字（来源标记为敏感，不预览）" : "文字：" + Short(Text, 26);
        return "";
    }

    public string Glyph() {
        if (Files.Count > 0) return Files.Count > 9 ? "9+" : Files.Count.ToString();
        if (Png != null) return "图";
        if (!string.IsNullOrEmpty(Text)) return "文";
        return "";
    }

    static string Short(string s, int n) {
        s = s.Replace("\r", " ").Replace("\n", " ").Replace("\t", " ").Trim();
        while (s.Contains("  ")) s = s.Replace("  ", " ");
        return s.Length > n ? s.Substring(0, n) + "…" : s;
    }
}

static class Native {
    [DllImport("user32.dll")] public static extern bool AddClipboardFormatListener(IntPtr h);
    [DllImport("user32.dll")] public static extern bool RemoveClipboardFormatListener(IntPtr h);
    [DllImport("user32.dll")] public static extern uint RegisterClipboardFormat(string name);
    [DllImport("user32.dll")] public static extern bool IsClipboardFormatAvailable(uint f);
    [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);
    [DllImport("user32.dll")] public static extern bool SetWindowPos(IntPtr h, IntPtr after, int x, int y, int cx, int cy, uint flags);
    [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr h, int cmd);
    [DllImport("user32.dll")] public static extern bool SetProcessDPIAware();
    [DllImport("user32.dll")] public static extern short GetAsyncKeyState(int key);
    [DllImport("user32.dll")] public static extern IntPtr GetDC(IntPtr h);
    [DllImport("user32.dll")] public static extern int ReleaseDC(IntPtr h, IntPtr dc);
    [DllImport("user32.dll")] public static extern bool UpdateLayeredWindow(IntPtr h, IntPtr dst, ref POINT pos, ref SIZE size, IntPtr src, ref POINT srcPos, int key, ref BLEND blend, int flags);
    [DllImport("gdi32.dll")] public static extern IntPtr CreateCompatibleDC(IntPtr dc);
    [DllImport("gdi32.dll")] public static extern bool DeleteDC(IntPtr dc);
    [DllImport("gdi32.dll")] public static extern IntPtr SelectObject(IntPtr dc, IntPtr obj);
    [DllImport("gdi32.dll")] public static extern bool DeleteObject(IntPtr obj);
    [DllImport("shell32.dll")] public static extern int SHQueryUserNotificationState(out int state);
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode)] public static extern IntPtr CreateJobObject(IntPtr attrs, string name);
    [DllImport("kernel32.dll")] public static extern bool SetInformationJobObject(IntPtr job, int infoClass, ref JOB_EXTENDED info, uint size);
    [DllImport("kernel32.dll")] public static extern bool AssignProcessToJobObject(IntPtr job, IntPtr process);
    [StructLayout(LayoutKind.Sequential)] public struct JOB_BASIC { public long UserTime, JobUserTime; public uint LimitFlags; public UIntPtr MinWs, MaxWs; public uint ActiveProcessLimit; public UIntPtr Affinity; public uint PriorityClass, SchedulingClass; }
    [StructLayout(LayoutKind.Sequential)] public struct IO_COUNTERS { public ulong R, W, O, RB, WB, OB; }
    [StructLayout(LayoutKind.Sequential)] public struct JOB_EXTENDED { public JOB_BASIC Basic; public IO_COUNTERS Io; public UIntPtr ProcessMemoryLimit, JobMemoryLimit, PeakProcessMemoryUsed, PeakJobMemoryUsed; }
    [StructLayout(LayoutKind.Sequential)] public struct POINT { public int X, Y; }
    [StructLayout(LayoutKind.Sequential)] public struct SIZE { public int W, H; }
    [StructLayout(LayoutKind.Sequential, Pack = 1)] public struct BLEND { public byte Op, Flags, Alpha, Format; }
}

class Ball : Form {
    const string RegKey = @"Software\EasyDrop";
    const string RunKey = @"Software\Microsoft\Windows\CurrentVersion\Run";
    static readonly string Home = AppDomain.CurrentDomain.BaseDirectory;
    static readonly uint FmtExclude = Native.RegisterClipboardFormat("ExcludeClipboardContentFromMonitorProcessing");
    static readonly uint FmtIgnore = Native.RegisterClipboardFormat("Clipboard Viewer Ignore");

    enum State { Idle, Fresh, Busy, Done, Fail }
    State state = State.Idle;
    string freshGlyph = "";
    double progress;
    int size;
    bool userHidden, autoHidden, hover, dragOver;
    bool mouseDown, dragging;
    Point downScreen, downLocation;
    DateTime freshUntil = DateTime.MinValue, flashUntil = DateTime.MinValue;
    IntPtr previousForeground;
    readonly ToolTip tip = new ToolTip { ShowAlways = true, InitialDelay = 400 };
    NotifyIcon tray;
    readonly System.Windows.Forms.Timer tick = new System.Windows.Forms.Timer { Interval = 700 };
    readonly System.Windows.Forms.Timer batchTimer = new System.Windows.Forms.Timer { Interval = 700 };
    readonly Dictionary<string, List<string>> batches = new Dictionary<string, List<string>>();
    readonly Queue<KeyValuePair<string, Payload>> jobs = new Queue<KeyValuePair<string, Payload>>();
    bool working;

    public Ball() {
        FormBorderStyle = FormBorderStyle.None;
        ShowInTaskbar = false;
        StartPosition = FormStartPosition.Manual;
        AllowDrop = true;
        Text = "EasyDrop";
        using (var g = Graphics.FromHwnd(IntPtr.Zero)) size = (int)Math.Round(44 * g.DpiX / 96f); // 不能用 CreateGraphics：会提前建窗口
        Size = new Size(size, size);
        Location = SavedLocation();
        tick.Tick += delegate { Heartbeat(); };
        batchTimer.Tick += delegate { batchTimer.Stop(); FlushBatches(); };
        DragEnter += OnDragEnter;
        DragLeave += delegate { dragOver = false; Render(); };
        DragDrop += OnDragDrop;
    }

    protected override CreateParams CreateParams {
        get {
            var cp = base.CreateParams;
            cp.ExStyle |= 0x80000 | 0x80 | 0x8 | 0x08000000; // LAYERED | TOOLWINDOW | TOPMOST | NOACTIVATE
            return cp;
        }
    }
    protected override bool ShowWithoutActivation { get { return true; } }

    protected override void OnHandleCreated(EventArgs e) {
        base.OnHandleCreated(e);
        Native.AddClipboardFormatListener(Handle);
        Render();
        tick.Start();
    }

    protected override void WndProc(ref Message m) {
        if (m.Msg == 0x031D) OnClipboardChanged(); // WM_CLIPBOARDUPDATE
        if (m.Msg == 0x0021) { m.Result = (IntPtr)3; return; } // WM_MOUSEACTIVATE → MA_NOACTIVATE
        base.WndProc(ref m);
    }

    // ---------- 外观 ----------
    void Render() {
        if (!IsHandleCreated || size <= 0) return;
        int s = size;
        Color fill; byte alpha = 255; string text = freshGlyph;
        switch (state) {
            case State.Fresh: fill = Color.FromArgb(36, 87, 230); break;
            case State.Busy: fill = Color.FromArgb(36, 87, 230); text = ((int)(progress * 100)) + "%"; break;
            case State.Done: fill = Color.FromArgb(23, 167, 101); text = "✓"; break;
            case State.Fail: fill = Color.FromArgb(220, 60, 60); text = "!"; break;
            default: fill = Color.FromArgb(70, 82, 110); text = ""; alpha = (byte)(hover || dragOver ? 235 : 120); break;
        }
        if (dragOver) fill = Color.FromArgb(36, 87, 230);
        using (var bmp = new Bitmap(s, s, PixelFormat.Format32bppPArgb))
        using (var g = Graphics.FromImage(bmp)) {
            g.SmoothingMode = SmoothingMode.AntiAlias;
            g.TextRenderingHint = TextRenderingHint.AntiAliasGridFit;
            g.Clear(Color.Transparent);
            float pad = s * 0.06f, d = s - 2 * pad;
            using (var shadow = new SolidBrush(Color.FromArgb(50, 0, 0, 0))) g.FillEllipse(shadow, pad, pad + s * 0.03f, d, d);
            using (var b = new SolidBrush(fill)) g.FillEllipse(b, pad, pad, d, d);
            using (var p = new Pen(Color.FromArgb(220, 255, 255, 255), Math.Max(1.5f, s / 22f))) g.DrawEllipse(p, pad, pad, d, d);
            if (state == State.Busy) {
                using (var p = new Pen(Color.White, s / 11f)) g.DrawArc(p, pad + s * 0.1f, pad + s * 0.1f, d - s * 0.2f, d - s * 0.2f, -90, (float)(360 * progress));
                text = "";
            }
            if (string.IsNullOrEmpty(text)) {
                // 纸飞机
                float c = s / 2f, r = d * 0.26f;
                var pts = new[] { new PointF(c - r, c - r * 0.05f), new PointF(c + r, c - r * 0.75f), new PointF(c + r * 0.25f, c + r * 0.85f), new PointF(c - r * 0.05f, c + r * 0.15f) };
                using (var b = new SolidBrush(Color.White)) g.FillPolygon(b, pts);
                using (var p = new Pen(fill, s / 26f)) g.DrawLine(p, pts[3], pts[1]);
            } else {
                float em = (text.Length >= 3 ? 0.27f : text.Length == 2 ? 0.34f : 0.42f) * s;
                using (var f = new Font("Microsoft YaHei UI", em, FontStyle.Bold, GraphicsUnit.Pixel))
                using (var b = new SolidBrush(Color.White))
                using (var fmt = new StringFormat { Alignment = StringAlignment.Center, LineAlignment = StringAlignment.Center })
                    g.DrawString(text, f, b, new RectangleF(0, s * 0.02f, s, s), fmt);
            }
            IntPtr screen = Native.GetDC(IntPtr.Zero), mem = Native.CreateCompatibleDC(screen);
            IntPtr hbmp = bmp.GetHbitmap(Color.FromArgb(0)), old = Native.SelectObject(mem, hbmp);
            var pos = new Native.POINT { X = Left, Y = Top };
            var sz = new Native.SIZE { W = s, H = s };
            var src = new Native.POINT();
            var blend = new Native.BLEND { Op = 0, Flags = 0, Alpha = alpha, Format = 1 };
            Native.UpdateLayeredWindow(Handle, screen, ref pos, ref sz, mem, ref src, 0, ref blend, 2);
            Native.SelectObject(mem, old); Native.DeleteObject(hbmp); Native.DeleteDC(mem); Native.ReleaseDC(IntPtr.Zero, screen);
        }
    }

    void SetState(State s) { state = s; Render(); }

    void Heartbeat() {
        ReceiverHost.Tick();
        // 全屏（游戏、全屏视频、演示）时自动隐藏
        int qs; bool full = Native.SHQueryUserNotificationState(out qs) == 0 && (qs == 2 || qs == 3 || qs == 4);
        if (full != autoHidden) { autoHidden = full; ApplyVisibility(); }
        if (state == State.Fresh && DateTime.Now > freshUntil) SetState(State.Idle);
        if ((state == State.Done || state == State.Fail) && DateTime.Now > flashUntil)
            SetState(DateTime.Now < freshUntil ? State.Fresh : State.Idle);
        if (Visible) Native.SetWindowPos(Handle, (IntPtr)(-1), 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010); // 保持置顶，不激活
    }

    void ApplyVisibility() {
        bool show = !userHidden && !autoHidden;
        if (show && !Visible) { Show(); Render(); }
        if (!show && Visible) Hide();
        if (userHidden && tray == null) {
            tray = new NotifyIcon { Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath), Text = "EasyDrop（点击显示悬浮球）", Visible = true };
            tray.MouseClick += delegate { userHidden = false; tray.Visible = false; tray.Dispose(); tray = null; ApplyVisibility(); };
        }
    }

    // ---------- 位置 ----------
    Point SavedLocation() {
        var wa = Screen.PrimaryScreen.WorkingArea;
        int x = wa.Right - size - 6, y = wa.Top + (int)(wa.Height * 0.62);
        using (var k = Registry.CurrentUser.OpenSubKey(RegKey)) {
            if (k != null) {
                object ox = k.GetValue("X"), oy = k.GetValue("Y");
                if (ox is int && oy is int) {
                    var p = new Point((int)ox, (int)oy);
                    if (Screen.AllScreens.Any(sc => sc.WorkingArea.Contains(p.X + size / 2, p.Y + size / 2))) { x = p.X; y = p.Y; }
                }
            }
        }
        return new Point(x, y);
    }

    void SnapToEdge() {
        var wa = Screen.FromPoint(new Point(Left + size / 2, Top + size / 2)).WorkingArea;
        int x = (Left + size / 2 < wa.Left + wa.Width / 2) ? wa.Left + 6 : wa.Right - size - 6;
        int y = Math.Max(wa.Top + 6, Math.Min(Top, wa.Bottom - size - 6));
        Location = new Point(x, y);
        Render();
        using (var k = Registry.CurrentUser.CreateSubKey(RegKey)) { k.SetValue("X", x); k.SetValue("Y", y); }
    }

    // ---------- 鼠标 ----------
    protected override void OnMouseEnter(EventArgs e) { hover = true; Render(); base.OnMouseEnter(e); }
    protected override void OnMouseLeave(EventArgs e) { hover = false; Render(); base.OnMouseLeave(e); }

    protected override void OnMouseDown(MouseEventArgs e) {
        if (e.Button == MouseButtons.Left) { mouseDown = true; dragging = false; downScreen = Cursor.Position; downLocation = Location; }
        base.OnMouseDown(e);
    }

    protected override void OnMouseMove(MouseEventArgs e) {
        if (mouseDown) {
            var p = Cursor.Position;
            int dx = p.X - downScreen.X, dy = p.Y - downScreen.Y;
            if (!dragging && Math.Abs(dx) + Math.Abs(dy) > 5) dragging = true;
            if (dragging) { Location = new Point(downLocation.X + dx, downLocation.Y + dy); Render(); }
        }
        base.OnMouseMove(e);
    }

    protected override void OnMouseUp(MouseEventArgs e) {
        if (e.Button == MouseButtons.Left && mouseDown) {
            mouseDown = false;
            if (dragging) SnapToEdge(); else ShowSendMenu(ReadClipboard(), "剪贴板");
        } else if (e.Button == MouseButtons.Right) ShowSettingsMenu();
        base.OnMouseUp(e);
    }

    // ---------- 剪贴板 ----------
    void OnClipboardChanged() {
        if (Native.IsClipboardFormatAvailable(FmtExclude) || Native.IsClipboardFormatAvailable(FmtIgnore)) return;
        string g = "";
        try {
            if (Clipboard.ContainsFileDropList()) { int n = Clipboard.GetFileDropList().Count; g = n > 9 ? "9+" : n.ToString(); }
            else if (Clipboard.ContainsImage() || Clipboard.ContainsData("PNG")) g = "图";
            else if (Clipboard.ContainsText()) g = "文";
        } catch { }
        if (g == "") return;
        freshUntil = DateTime.Now.AddMinutes(2);
        freshGlyph = g;
        if (state == State.Idle || state == State.Fresh) SetState(State.Fresh); else Render();
    }

    static Payload ReadClipboard() {
        var p = new Payload();
        for (int attempt = 0; attempt < 5; attempt++) {
            try {
                p = new Payload();
                p.Sensitive = Native.IsClipboardFormatAvailable(FmtExclude) || Native.IsClipboardFormatAvailable(FmtIgnore);
                var data = Clipboard.GetDataObject();
                if (data == null) return p;
                FromData(data, p);
                return p;
            } catch (ExternalException) { Thread.Sleep(60); }
        }
        return p;
    }

    static void FromData(IDataObject data, Payload p) {
        if (data.GetDataPresent(DataFormats.FileDrop)) {
            var files = data.GetData(DataFormats.FileDrop) as string[];
            if (files != null && files.Length > 0) { p.Files.AddRange(files); return; }
        }
        if (data.GetDataPresent("PNG")) {
            var s = data.GetData("PNG") as Stream;
            if (s != null) {
                using (var ms = new MemoryStream()) { s.CopyTo(ms); p.Png = ms.ToArray(); }
                try { using (var img = Image.FromStream(new MemoryStream(p.Png))) p.ImageSize = img.Size; return; } catch { p.Png = null; }
            }
        }
        if (data.GetDataPresent(DataFormats.Bitmap)) {
            var img = data.GetData(DataFormats.Bitmap) as Image;
            if (img != null) {
                using (img) using (var ms = new MemoryStream()) { img.Save(ms, ImageFormat.Png); p.Png = ms.ToArray(); p.ImageSize = img.Size; }
                return;
            }
        }
        if (data.GetDataPresent(DataFormats.UnicodeText)) p.Text = data.GetData(DataFormats.UnicodeText) as string;
        else if (data.GetDataPresent(DataFormats.Text)) p.Text = data.GetData(DataFormats.Text) as string;
    }

    // ---------- 拖放 ----------
    void OnDragEnter(object sender, DragEventArgs e) {
        bool ok = e.Data.GetDataPresent(DataFormats.FileDrop) || e.Data.GetDataPresent(DataFormats.Bitmap) || e.Data.GetDataPresent("PNG") || e.Data.GetDataPresent(DataFormats.UnicodeText) || e.Data.GetDataPresent(DataFormats.Text);
        e.Effect = ok ? DragDropEffects.Copy : DragDropEffects.None;
        dragOver = ok; Render();
    }

    void OnDragDrop(object sender, DragEventArgs e) {
        dragOver = false; Render();
        var p = new Payload();
        try { FromData(e.Data, p); } catch (Exception ex) { Fail("读取拖入内容失败：" + ex.Message); return; }
        // 拖放回调里不能弹模态菜单，稍后再弹
        BeginInvoke((Action)(() => ShowSendMenu(p, "拖入")));
    }

    // ---------- 菜单 ----------
    ContextMenuStrip NewMenu() {
        var m = new ContextMenuStrip { ShowImageMargin = false, Font = new Font("Microsoft YaHei UI", 10f) };
        m.Closed += delegate {
            if (previousForeground != IntPtr.Zero) Native.SetForegroundWindow(previousForeground);
            previousForeground = IntPtr.Zero;
            BeginInvoke((Action)(() => m.Dispose()));
        };
        return m;
    }

    void PopUp(ContextMenuStrip m) {
        previousForeground = Native.GetForegroundWindow();
        Native.SetForegroundWindow(Handle); // 让菜单在点别处时能正常收起
        var wa = Screen.FromControl(this).WorkingArea;
        var ms = m.GetPreferredSize(Size.Empty);
        int x = Left + size / 2 < wa.Left + wa.Width / 2 ? Right + 4 : Left - ms.Width - 4;
        int y = Math.Max(wa.Top, Math.Min(Top, wa.Bottom - ms.Height));
        m.Show(new Point(x, y));
        // 不依赖前台焦点：菜单外按下鼠标、按 Esc 都主动收起（悬浮球不抢焦点，菜单收不到这些消息）
        var watch = new System.Windows.Forms.Timer { Interval = 40 };
        bool wasDown = true; // 打开菜单的那次点击可能还没松开
        watch.Tick += delegate {
            if (!m.Visible) { watch.Stop(); watch.Dispose(); return; }
            bool down = (Native.GetAsyncKeyState(0x01) & 0x8000) != 0 || (Native.GetAsyncKeyState(0x02) & 0x8000) != 0 || (Native.GetAsyncKeyState(0x04) & 0x8000) != 0;
            bool inside = m.Bounds.Contains(Cursor.Position) || Bounds.Contains(Cursor.Position);
            if ((down && !wasDown && !inside) || (Native.GetAsyncKeyState(0x1B) & 0x8000) != 0) { m.Close(); }
            wasDown = down;
        };
        watch.Start();
    }

    void ShowSendMenu(Payload p, string source) {
        var m = NewMenu();
        if (p.Empty) {
            m.Items.Add(new ToolStripLabel(source + "里没有可发送的内容") { ForeColor = Color.Gray });
            m.Items.Add(new ToolStripLabel("先复制文字、图片或文件，或直接拖到球上") { ForeColor = Color.Gray });
        } else {
            m.Items.Add(new ToolStripLabel(source + " · " + p.Describe()) { ForeColor = Color.DimGray });
            m.Items.Add(new ToolStripSeparator());
            var phone = new ToolStripMenuItem("发到手机") { Font = new Font(m.Font, FontStyle.Bold) };
            phone.Click += delegate { Send("phone", p); };
            var ipad = new ToolStripMenuItem("发到 iPad");
            ipad.Click += delegate { Send("ipad", p); };
            m.Items.Add(phone); m.Items.Add(ipad);
        }
        PopUp(m);
    }

    void ShowSettingsMenu() {
        var m = NewMenu();
        bool auto;
        using (var k = Registry.CurrentUser.OpenSubKey(RunKey)) auto = k != null && k.GetValue("EasyDrop") != null;
        var autostart = new ToolStripMenuItem("开机自动启动") { Checked = auto, CheckOnClick = true };
        autostart.Click += delegate {
            using (var k = Registry.CurrentUser.CreateSubKey(RunKey)) {
                if (autostart.Checked) k.SetValue("EasyDrop", "\"" + Application.ExecutablePath + "\""); else k.DeleteValue("EasyDrop", false);
            }
        };
        var hide = new ToolStripMenuItem("隐藏悬浮球（点托盘图标恢复）");
        hide.Click += delegate { userHidden = true; ApplyVisibility(); };
        var quit = new ToolStripMenuItem(ReceiverHost.Installed ? "退出 EasyDrop（同时停止电脑接收）" : "退出 EasyDrop");
        quit.Click += delegate { Application.Exit(); };
        m.ShowImageMargin = true;
        var clip = ReadClipboard();
        if (!clip.Empty) {
            m.Items.Add(new ToolStripLabel("剪贴板 · " + clip.Describe()) { ForeColor = Color.DimGray });
            m.Items.Add("发到手机", null, delegate { Send("phone", clip); });
            m.Items.Add("发到 iPad", null, delegate { Send("ipad", clip); });
            m.Items.Add(new ToolStripSeparator());
        }
        if (ReceiverHost.Installed) {
            m.Items.Add(new ToolStripLabel("电脑接收 · " + ReceiverHost.Status) { ForeColor = Color.DimGray });
            string folder = ReceiverHost.Destination();
            if (folder != null) m.Items.Add("打开接收文件夹", null, delegate { Directory.CreateDirectory(folder); Process.Start("explorer.exe", "\"" + folder + "\""); });
            m.Items.Add(new ToolStripSeparator());
        }
        m.Items.Add("安装手机接收和 iPad 分享", null, delegate {
            var url = new Uri(File.ReadAllLines(System.IO.Path.Combine(Home, "sender.conf"))[0].TrimEnd('/') + "/setup/");
            if (url.Scheme == "https") Process.Start(url.AbsoluteUri);
        });
        m.Items.Add(new ToolStripSeparator());
        m.Items.AddRange(new ToolStripItem[] { autostart, hide, quit });
        PopUp(m);
    }

    // ---------- 发送 ----------
    static string Label(string target) { return target == "phone" ? "手机" : "iPad"; }

    void Send(string target, Payload p) {
        if (p.Empty) { Fail("没有可发送的内容"); return; }
        jobs.Enqueue(new KeyValuePair<string, Payload>(target, p));
        if (!working) NextJob();
    }

    static void BuildItems(Payload p, List<Item> items) {
        foreach (string f in p.Files) items.Add(FileItem(f));
        if (p.Png != null) items.Add(new Item { Name = "图片-" + DateTime.Now.ToString("yyyyMMdd-HHmmss") + ".png", Data = p.Png });
        if (items.Count == 0 && !string.IsNullOrEmpty(p.Text)) items.Add(new Item { Text = p.Text });
    }

    static Item FileItem(string path) {
        path = path.TrimEnd('\\');
        if (Directory.Exists(path)) {
            string dir = System.IO.Path.Combine(System.IO.Path.GetTempPath(), "EasyDrop", Guid.NewGuid().ToString("N"));
            Directory.CreateDirectory(dir);
            string zip = System.IO.Path.Combine(dir, System.IO.Path.GetFileName(path) + ".zip");
            // 手动写条目，统一用 / 分隔（.NET Framework 旧行为会写反斜杠，手机/iPad 解压会出错）
            string root = System.IO.Path.GetFileName(path);
            var item = new Item { Path = zip, Name = System.IO.Path.GetFileName(zip), Temporary = true };
            try {
              using (var archive = ZipFile.Open(zip, ZipArchiveMode.Create)) {
                foreach (string f in Directory.EnumerateFiles(path, "*", SearchOption.AllDirectories)) {
                    string rel = root + "/" + f.Substring(path.Length).TrimStart('\\').Replace('\\', '/');
                    archive.CreateEntryFromFile(f, rel, CompressionLevel.Fastest);
                }
            }
              return item;
            } catch { item.Cleanup(); throw; }
        }
        if (!File.Exists(path)) throw new IOException("找不到文件：" + path);
        return new Item { Path = path, Name = System.IO.Path.GetFileName(path) };
    }

    // 资源管理器每个选中项各启动一次 send 进程，这里把 0.7 秒内的合并成一次上传
    public void AddExplorerFile(string target, string path) {
        List<string> list;
        if (!batches.TryGetValue(target, out list)) batches[target] = list = new List<string>();
        if (!list.Contains(path)) list.Add(path);
        batchTimer.Stop(); batchTimer.Start();
    }

    void FlushBatches() {
        foreach (var kv in batches.ToList()) {
            var p = new Payload(); p.Files.AddRange(kv.Value);
            Send(kv.Key, p);
        }
        batches.Clear();
    }

    void NextJob() {
        if (jobs.Count == 0) { working = false; return; }
        working = true;
        var job = jobs.Dequeue();
        progress = 0; SetState(State.Busy);
        var t = new Thread(() => {
            string error = null;
            var items = new List<Item>();
            try {
                BuildItems(job.Value, items);
                Uploader.Upload(job.Key, items, (done, total) => {
                    double v = total > 0 ? (double)done / total : 0;
                    if (v - progress >= 0.02 || v >= 1) BeginInvoke((Action)(() => { progress = v; Render(); }));
                });
            } catch (Exception ex) { error = ex.Message; }
            finally {
                foreach (var it in items) it.Cleanup();
            }
            BeginInvoke((Action)(() => {
                if (error == null) {
                    int n = items.Count;
                    flashUntil = DateTime.Now.AddSeconds(1.8);
                    freshUntil = DateTime.MinValue;
                    SetState(State.Done);
                    Tip((n == 1 && items[0].Text != null ? "文字" : n + " 个文件") + "已上传，等待" + Label(job.Key) + "接收");
                } else Fail("没发到" + Label(job.Key) + "：" + error);
                NextJob();
            }));
        }) { IsBackground = true };
        t.Start();
    }

    void Fail(string message) {
        flashUntil = DateTime.Now.AddSeconds(4);
        SetState(State.Fail);
        Tip(message);
    }

    void Tip(string text) {
        if (!Visible) return;
        var wa = Screen.FromControl(this).WorkingArea;
        int w = TextRenderer.MeasureText(text, SystemFonts.StatusFont).Width + 24;
        int x = Left + size / 2 < wa.Left + wa.Width / 2 ? size + 6 : -w - 6;
        tip.Show(text, this, x, size / 4, 4000);
    }

    // ---------- 入口 ----------
    public static void Log(string text) {
        try {
            string f = System.IO.Path.Combine(Home, "easydrop.log");
            if (File.Exists(f) && new FileInfo(f).Length > 512 * 1024) File.Delete(f);
            File.AppendAllText(f, DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss ") + text + Environment.NewLine, Encoding.UTF8);
        } catch { }
    }

    static readonly string PipeName = "EasyDrop-" + Environment.UserName;

    static bool Forward(string target, string path, int timeoutMs) {
        try {
            using (var c = new NamedPipeClientStream(".", PipeName, PipeDirection.Out)) {
                c.Connect(timeoutMs);
                byte[] b = Encoding.UTF8.GetBytes(target + "\n" + path);
                c.Write(b, 0, b.Length);
                c.Flush();
                return true;
            }
        } catch { return false; }
    }

    void ServePipe() {
        var t = new Thread(() => {
            while (true) {
                try {
                    using (var s = new NamedPipeServerStream(PipeName, PipeDirection.In, NamedPipeServerStream.MaxAllowedServerInstances)) {
                        s.WaitForConnection();
                        using (var r = new StreamReader(s, Encoding.UTF8)) {
                            string target = r.ReadLine(), path = r.ReadToEnd();
                            if (target == "show") BeginInvoke((Action)(() => { userHidden = false; if (tray != null) { tray.Visible = false; tray.Dispose(); tray = null; } ApplyVisibility(); }));
                            else if ((target == "phone" || target == "ipad") && !string.IsNullOrEmpty(path))
                                BeginInvoke((Action)(() => AddExplorerFile(target, path)));
                        }
                    }
                } catch { Thread.Sleep(200); }
            }
        }) { IsBackground = true };
        t.Start();
    }

    [STAThread]
    static int Main(string[] args) {
        try { Native.SetProcessDPIAware(); } catch { }
        ServicePointManager.SecurityProtocol = SecurityProtocolType.Tls12;
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        // 出错只写日志，不弹 .NET 异常对话框
        Application.SetUnhandledExceptionMode(UnhandledExceptionMode.CatchException);
        Application.ThreadException += (s, e) => Log(e.Exception.ToString());
        AppDomain.CurrentDomain.UnhandledException += (s, e) => Log(e.ExceptionObject.ToString());

        bool send = args.Length >= 3 && args[0] == "send" && (args[1] == "phone" || args[1] == "ipad");
        if (args.Length >= 1 && args[0] == "test-send" && args.Length >= 3) {
            // 命令行自检：EasyDrop.exe test-send phone 文件…
            var items = new List<Item>();
            try { foreach (string f in args.Skip(2)) items.Add(FileItem(f)); Uploader.Upload(args[1], items, null); return 0; }
            catch (Exception ex) { Console.WriteLine("FAIL " + ex.Message); return 1; }
            finally { foreach (var it in items) it.Cleanup(); }
        }
        string path = send ? string.Join(" ", args.Skip(2)) : null;
        if (send && Forward(args[1], path, 300)) return 0;

        bool first;
        using (var mutex = new Mutex(true, @"Local\EasyDropBall-" + Environment.UserName, out first)) {
            if (!first) {
                // 已有实例（或正在启动）：转交
                for (int i = 0; i < 40; i++) if (Forward(send ? args[1] : "show", send ? path : "", 250)) return 0;
                if (send) MessageBox.Show("EasyDrop 没有响应，请稍后再试。", "EasyDrop");
                return 1;
            }
            ReceiverHost.Init();
            using (var ball = new Ball()) {
                ball.ServePipe();
                ball.Show();
                if (send) ball.AddExplorerFile(args[1], path);
                Application.Run(ball);
                ReceiverHost.Stop();
                if (ball.IsHandleCreated) Native.RemoveClipboardFormatListener(ball.Handle);
                if (ball.tray != null) ball.tray.Dispose();
            }
        }
        return 0;
    }
}

// 电脑接收（desktop/receiver.py）由悬浮球启动和看管：一个程序、一个开机自启。
// 安装目录里有 receiver.py + receiver.json 才启用；receiver.json 的 "pythonw" 指定解释器。
// 子进程放进"随父进程关闭"的作业对象：悬浮球退出或崩溃，接收程序一起结束，不会留孤儿进程。
static class ReceiverHost {
    static readonly string Home = AppDomain.CurrentDomain.BaseDirectory;
    static readonly string Script = Path.Combine(Home, "receiver.py");
    static readonly string Config = Path.Combine(Home, "receiver.json");
    static IntPtr job;
    static Process proc;
    static DateTime started, next = DateTime.MinValue;
    static double backoff = 5;
    public static string Status = "未安装";
    public static bool Installed { get { return File.Exists(Script) && File.Exists(Config); } }

    public static void Init() {
        job = Native.CreateJobObject(IntPtr.Zero, null);
        var info = new Native.JOB_EXTENDED();
        info.Basic.LimitFlags = 0x2000; // JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        Native.SetInformationJobObject(job, 9, ref info, (uint)Marshal.SizeOf(info));
    }

    static string JsonString(string key) {
        try {
            var m = Regex.Match(File.ReadAllText(Config, Encoding.UTF8), "\"" + key + "\"\\s*:\\s*\"((?:[^\"\\\\]|\\\\.)*)\"");
            return m.Success ? Regex.Unescape(m.Groups[1].Value) : null;
        } catch { return null; }
    }

    public static string Destination() { return Installed ? JsonString("destination") : null; }

    public static void Tick() {
        if (!Installed) { Status = "未安装"; return; }
        if (proc != null) {
            if (!proc.HasExited) { Status = "运行中"; return; }
            bool quick = (DateTime.Now - started).TotalSeconds < 30;
            backoff = quick ? Math.Min(backoff * 2, 120) : 5;
            next = DateTime.Now.AddSeconds(backoff);
            Ball.Log("电脑接收退出（代码 " + proc.ExitCode + "），" + backoff + " 秒后重启。另一个接收程序在运行时也会这样，属正常。");
            proc.Dispose(); proc = null;
        }
        if (DateTime.Now < next) { Status = "等待重启"; return; }
        if (LockedByOther()) { Status = "运行中（由其他程序启动）"; next = DateTime.Now.AddSeconds(15); backoff = 5; return; }
        string pythonw = JsonString("pythonw") ?? "pythonw.exe";
        try {
            var psi = new ProcessStartInfo(pythonw, "\"" + Script + "\" --config \"" + Config + "\"") {
                UseShellExecute = false, CreateNoWindow = true, WorkingDirectory = Home };
            proc = Process.Start(psi);
            started = DateTime.Now;
            if (job != IntPtr.Zero) Native.AssignProcessToJobObject(job, proc.Handle);
            Status = "运行中";
        } catch (Exception ex) {
            proc = null; next = DateTime.Now.AddSeconds(60); Status = "启动失败";
            Ball.Log("电脑接收启动失败：" + pythonw + "：" + ex.Message);
        }
    }

    // receiver.py 运行时锁住 receiver.lock 的第 0 字节；锁得上说明没有别的接收程序在跑
    static bool LockedByOther() {
        try {
            using (var fs = new FileStream(Path.Combine(Home, "receiver.lock"), FileMode.OpenOrCreate, FileAccess.ReadWrite, FileShare.ReadWrite | FileShare.Delete)) {
                fs.Lock(0, 1); fs.Unlock(0, 1); return false;
            }
        } catch (IOException) { return true; }
        catch { return false; }
    }

    public static void Stop() {
        try { if (proc != null && !proc.HasExited) proc.Kill(); } catch { }
    }
}

static class Uploader {
    static readonly string Home = AppDomain.CurrentDomain.BaseDirectory;

    public static void Upload(string target, List<Item> items, Action<long, long> progress) {
        string[] conf = File.ReadAllLines(Path.Combine(Home, "sender.conf"));
        if (conf.Length < 2) throw new Exception("sender.conf 不完整");
        var baseUri = new Uri(conf[0].Trim().TrimEnd('/'));
        bool local = baseUri.IsLoopback && baseUri.Scheme == "http";
        if (baseUri.Scheme != "https" && !local) throw new Exception("服务器地址必须是 https");
        var uri = new Uri(baseUri + "/send/pc/" + target);

        string id = Guid.NewGuid().ToString();
        string boundary = "----EasyDrop" + id;
        var heads = new List<byte[]>();
        long total = 0;
        foreach (var it in items) {
            string h = it.Text != null
                ? "--" + boundary + "\r\nContent-Disposition: form-data; name=\"text\"\r\nContent-Type: text/plain; charset=utf-8\r\n\r\n"
                : "--" + boundary + "\r\nContent-Disposition: form-data; name=\"files\"; filename=\"" + it.Name.Replace("\"", "'") + "\"\r\nContent-Type: application/octet-stream\r\n\r\n";
            byte[] hb = Encoding.UTF8.GetBytes(h);
            heads.Add(hb);
            long len = it.Text != null ? Encoding.UTF8.GetByteCount(it.Text) : it.Data != null ? it.Data.Length : new FileInfo(it.Path).Length;
            total += hb.Length + len + 2;
        }
        byte[] tail = Encoding.ASCII.GetBytes("--" + boundary + "--\r\n");
        total += tail.Length;

        var pending = new List<Task<byte[]>>();
        const int block = 4 * 1024 * 1024;
        byte[] buffer = new byte[(int)Math.Min(total, block)];
        int used = 0;
        long queued = 0, confirmed = 0;
        string chunks = uri + "/chunks/" + id + "?parallel=true&offset=";
        string key = conf[1].Trim();
        ServicePointManager.FindServicePoint(uri).ConnectionLimit = 4;
        Func<byte[]> take = () => {
            int index = Task.WaitAny(pending.ToArray());
            var task = pending[index];
            pending.RemoveAt(index);
            byte[] done = task.GetAwaiter().GetResult();
            confirmed += done.Length;
            if (progress != null) progress(Math.Min(confirmed, total - 1), total);
            return done;
        };
        Action flush = () => {
            byte[] part = buffer;
            int length = used;
            string url = chunks + queued;
            pending.Add(Task.Run(() => {
                Post(url, key, part, length, null);
                return part;
            }));
            queued += length;
            used = 0;
            buffer = pending.Count == 4 ? take() : new byte[block];
        };
        Action<byte[], int> write = (bytes, length) => {
            int start = 0;
            while (start < length) {
                if (used == buffer.Length) flush();
                int n = Math.Min(length - start, buffer.Length - used);
                Buffer.BlockCopy(bytes, start, buffer, used, n);
                start += n;
                used += n;
            }
        };
        try {
            byte[] buf = new byte[256 * 1024];
            for (int i = 0; i < items.Count; i++) {
                var it = items[i];
                write(heads[i], heads[i].Length);
                using (Stream src = it.Text != null ? (Stream)new MemoryStream(Encoding.UTF8.GetBytes(it.Text))
                           : it.Data != null ? (Stream)new MemoryStream(it.Data)
                           : new FileStream(it.Path, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete)) {
                    int n;
                    while ((n = src.Read(buf, 0, buf.Length)) > 0) write(buf, n);
                }
                write(new byte[] { 13, 10 }, 2);
            }
            write(tail, tail.Length);
            if (queued + used != total) throw new IOException("文件大小已变化，请重新发送");
            if (queued == 0) {
                Post(uri.ToString(), key, buffer, used, boundary);
            } else {
                if (used > 0) flush();
                while (pending.Count > 0) take();
                Post(chunks + total + "&count=" + items.Count, key, buffer, 0, null);
            }
        } finally {
            // Observe outstanding requests on failure. No commit is sent in that case.
            foreach (var task in pending) {
                try { task.Wait(); } catch (AggregateException) { }
            }
        }
        if (progress != null) progress(total, total);
    }

    static void Post(string url, string key, byte[] data, int length, string boundary) {
        for (int attempt = 0; ; attempt++) {
            var req = (HttpWebRequest)WebRequest.Create(url);
            req.Method = "POST";
            req.AllowAutoRedirect = false;
            req.AllowWriteStreamBuffering = false;
            req.ContentLength = length;
            req.ContentType = boundary == null ? "application/octet-stream" : "multipart/form-data; boundary=" + boundary;
            req.UserAgent = "EasyDrop-PC/3";
            req.Headers["X-EasyDrop-Key"] = key;
            req.Timeout = req.ReadWriteTimeout = 120000;
            try {
                if (length > 0) using (var output = req.GetRequestStream()) output.Write(data, 0, length);
                using (var res = (HttpWebResponse)req.GetResponse()) {
                    if (res.StatusCode != HttpStatusCode.OK) throw new Exception("服务器返回 " + (int)res.StatusCode);
                    return;
                }
            } catch (WebException ex) {
                using (var res = ex.Response as HttpWebResponse) {
                    int code = res == null ? 0 : (int)res.StatusCode;
                    if (code == 401) throw new Exception("发送密钥无效，请重新安装 EasyDrop");
                    if (code == 413) throw new Exception("文件太大");
                    if (code == 404) throw new Exception("服务器需要更新");
                    if (boundary != null || attempt == 3 || (code > 0 && code < 500 && code != 408 && code != 429))
                        throw new Exception(code == 0 ? "网络错误：" + ex.Message : "服务器返回 " + code);
                }
            } catch (IOException) {
                if (boundary != null || attempt == 3) throw;
            }
            Thread.Sleep(1000 << attempt);
        }
    }
}
