using System;
using System.Collections.Generic;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Linq;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Forms;

namespace ZorvakSetup
{
    /// <summary>The colours of the ZorvakOS desktop.</summary>
    static class Look
    {
        public static readonly Color Ground = ColorTranslator.FromHtml("#070708"), Raised = ColorTranslator.FromHtml("#1a1a1e"),
            Text = ColorTranslator.FromHtml("#efece8"), Quiet = ColorTranslator.FromHtml("#a19da0"),
            Red = ColorTranslator.FromHtml("#e5132b"), RedText = ColorTranslator.FromHtml("#ff4a5c");
    }

    /// <summary>A button with the desktop's cut corners.</summary>
    class CutButton : Button
    {
        public CutButton(string name, string text, bool main)
        {
            Name = name;
            Text = text;
            AutoSize = true;
            Padding = new Padding(14, 7, 14, 7);
            Margin = new Padding(0, 0, 12, 0);
            FlatStyle = FlatStyle.Flat;
            FlatAppearance.BorderSize = 0;
            BackColor = main ? Look.Red : Look.Raised;
            ForeColor = main ? Color.White : Look.Text;
        }

        protected override void OnSizeChanged(EventArgs e)
        {
            base.OnSizeChanged(e);
            int cut = Height / 4;
            using (var path = new GraphicsPath())
            {
                path.AddPolygon(new[] { new Point(0, 0), new Point(Width - cut, 0), new Point(Width, cut), new Point(Width, Height), new Point(cut, Height), new Point(0, Height - cut) });
                Region = new Region(path);
            }
        }
    }

    class SetupWindow : Form
    {
        readonly FlowLayoutPanel page = new FlowLayoutPanel { Dock = DockStyle.Fill, FlowDirection = FlowDirection.TopDown, WrapContents = false, AutoScroll = true, Padding = new Padding(36, 28, 36, 20) };
        Computer computer;
        string version;
        Account account;
        CancellationTokenSource work; // while something runs
        bool prepared;

        public SetupWindow()
        {
            SuspendLayout();
            Font = new Font("Segoe UI", 11f);
            AutoScaleDimensions = new SizeF(96, 96);
            AutoScaleMode = AutoScaleMode.Dpi;
            ClientSize = new Size(720, 560);
            FormBorderStyle = FormBorderStyle.FixedSingle;
            MaximizeBox = false;
            StartPosition = FormStartPosition.CenterScreen;
            Text = "ZorvakOS Setup";
            BackColor = Look.Ground;
            ForeColor = Look.Text;
            Controls.Add(page);
            ResumeLayout();
            Shown += delegate { Begin(); };
        }

        // Every page is a heading, some text and a row of buttons.
        void Show(string heading, params Control[] content)
        {
            page.SuspendLayout();
            foreach (Control old in page.Controls.Cast<Control>().ToList()) old.Dispose();
            page.Controls.Clear();
            page.Controls.Add(Line("heading", heading, Look.Text, 20f));
            page.Controls.AddRange(content);
            page.ResumeLayout();
            TextBox first = content.OfType<TextBox>().FirstOrDefault();
            if (first != null) first.Focus();
        }

        Label Line(string name, string text, Color color, float size = 11f)
        {
            return new Label { Name = name, Text = text, ForeColor = color, Font = new Font("Segoe UI", size), AutoSize = true, UseMnemonic = false,
                MaximumSize = new Size(page.ClientSize.Width - page.Padding.Horizontal - 10, 0), Margin = new Padding(0, 0, 0, 14) };
        }

        TextBox Field(string name, bool secret)
        {
            return new TextBox { Name = name, UseSystemPasswordChar = secret, Width = page.ClientSize.Width / 2, BackColor = Look.Raised, ForeColor = Look.Text,
                BorderStyle = BorderStyle.FixedSingle, Margin = new Padding(0, 0, 0, 12) };
        }

        Control Row(params Control[] buttons)
        {
            var row = new FlowLayoutPanel { AutoSize = true, Margin = new Padding(0, 10, 0, 0) };
            row.Controls.AddRange(buttons);
            return row;
        }

        CutButton Do(string name, string text, bool main, Action action)
        {
            var button = new CutButton(name, text, main);
            button.Click += delegate { action(); };
            return button;
        }

        // Runs something slow away from the window, then goes on in the window.
        async void Run(string heading, Action<CancellationToken> slow, Action done, bool canCancel = false)
        {
            work = new CancellationTokenSource();
            var bar = new ProgressBar { Name = "bar", Width = page.ClientSize.Width - page.Padding.Horizontal - 10, Height = Font.Height / 2, Margin = new Padding(0, 0, 0, 14) };
            Label status = Line("status", " ", Look.Quiet);
            CutButton cancel = Do("cancel", "Cancel", false, () => work.Cancel());
            cancel.Visible = canCancel;
            cancel.Click += delegate { cancel.Enabled = false; };
            Show(heading, bar, status, Row(cancel));
            if (!canCancel) bar.Style = ProgressBarStyle.Marquee;
            report = (text, percent) => BeginInvoke((Action)(() =>
            {
                if (status.IsDisposed) return;
                status.Text = text;
                bar.Value = Math.Max(0, Math.Min(100, percent));
            }));
            Exception problem = null;
            try
            {
                CancellationToken token = work.Token;
                await Task.Run(() => slow(token));
            }
            catch (Exception caught)
            {
                problem = caught;
            }
            work = null;
            if (problem is OperationCanceledException) Begin();
            else if (problem != null) Problem(problem);
            else done();
        }

        Action<string, int> report;

        void Problem(Exception problem)
        {
            string text = problem is SetupException ? problem.Message : "Something unexpected happened: " + problem.Message;
            if (problem is SetupException && problem.InnerException != null) text += "\n\n" + problem.InnerException.Message;
            Show("This did not work", Line("problem", text, Look.RedText), Line("safe", "Windows and your files are as they were.", Look.Quiet),
                Row(Do("again", "Try again", true, Begin), Do("close", "Close", false, Close)));
        }

        void Begin()
        {
            prepared = false;
            string last = null;
            Run("Looking at this computer", _ =>
            {
                if (Changes.Exist)
                {
                    last = Changes.LastResult() ?? (Changes.Get("Restarted") == 1
                        ? "The installer did not start or was interrupted, before it erased anything."
                        : "ZorvakOS Setup stopped before it was finished.");
                    Changes.Undo();
                }
                computer = Computer.Look();
            }, () => Start(last));
        }

        void Start(string last)
        {
            var content = new List<Control>();
            if (last != null)
                content.Add(Line("last", last + "\nWindows and your files are as they were, and the space on the disk is given back.", Look.RedText));
            foreach (string stop in computer.Stops) content.Add(Line("stop", stop, Look.RedText));
            if (computer.Stops.Count > 0)
            {
                content.Add(Line("safe", "ZorvakOS cannot be installed here for now. Nothing was changed.", Look.Quiet));
                content.Add(Row(Do("again", "Look again", true, Begin), Do("close", "Close", false, Close)));
                Show("Not on this computer", content.ToArray());
                return;
            }
            if (computer.SecureBoot)
            {
                content.Add(Line("secureboot", "Secure Boot is on, and ZorvakOS does not start with it. Turn it off in the computer's firmware settings: " +
                    "look for \"Secure Boot\" under Security or Boot, set it to Disabled, and save. Then open this program again.", Look.Text));
                if (computer.Disk != null && BitLocker.IsOn())
                    content.Add(Line("note", "This disk is encrypted (BitLocker, or \"device encryption\" in Windows Home). Changing Secure Boot can make Windows ask for the recovery key. " +
                        "This button pauses the encryption lock for the next few starts to avoid that. Have the key ready anyway: it is at aka.ms/myrecoverykey.", Look.Quiet));
                content.Add(Line("save", "The button restarts the computer. Save your work first.", Look.Quiet));
                content.Add(Row(Do("firmware", "Restart into firmware settings", true, () => Run("Restarting", _ => Setup.OpenFirmwareSettings(), () => { })),
                    Do("close", "Close", false, Close)));
                Show("Turn off Secure Boot first", content.ToArray());
                return;
            }
            content.Add(Line("intro", "This replaces Windows with ZorvakOS, without a USB drive. First it downloads ZorvakOS (about 7 GB) while you can keep using " +
                "the computer. Then it asks you once more. Until that last yes, nothing is erased and you can stop at any time.", Look.Text));
            content.Add(Line("backup", "Copy the files you want to keep to another drive or online now. Everything on this disk will be erased at the end.", Look.RedText));
            foreach (string note in computer.Notes) content.Add(Line("note", note, Look.Quiet));
            var choice = new ComboBox { Name = "version", DropDownStyle = ComboBoxStyle.DropDownList, FlatStyle = FlatStyle.Flat, BackColor = Look.Raised, ForeColor = Look.Text,
                Width = page.ClientSize.Width / 2, AccessibleName = "Graphics" };
            choice.Items.AddRange(new object[] { "AMD, Intel or older NVIDIA", "NVIDIA GTX 16, RTX 20 or newer" });
            choice.SelectedIndex = computer.HasNewNvidia ? 1 : 0;
            content.Add(Line("graphics", "Graphics of this computer", Look.Quiet));
            content.Add(choice);
            content.Add(Row(Do("next", "Continue", true, () =>
            {
                version = choice.SelectedIndex == 1 ? "zorvakos-nvidia" : "zorvakos";
                AskAccount();
            }), Do("close", "Close", false, Close)));
            Show("Install ZorvakOS", content.ToArray());
        }

        void AskAccount()
        {
            TextBox name = Field("name", false), password = Field("password", true), again = Field("again", true);
            name.Text = Account.Suggest();
            Label problem = Line("problem", " ", Look.RedText);
            CutButton go = Do("download", "Download", true, () =>
            {
                string wrong = Account.ProblemWith(name.Text, password.Text, again.Text);
                problem.Text = wrong ?? " ";
                if (wrong != null) return;
                account = new Account { Name = name.Text, PasswordHash = PasswordHash.Make(password.Text) };
                Run("Getting ZorvakOS ready", token => new Setup(report).Prepare(version, account, token), LastYes, true);
            });
            Show("Your account in ZorvakOS", Line("nameLabel", "Name", Look.Quiet), name, Line("passwordLabel", "Password", Look.Quiet), password,
                Line("againLabel", "Password again", Look.Quiet), again, problem, Row(go, Do("back", "Back", false, () => Start(null))));
            AcceptButton = go;
        }

        void LastYes()
        {
            prepared = true;
            WindowsDisk disk = WindowsDisk.Find();
            string drives = string.Join(", ", disk.Partitions.Where(p => p.Letter != "" && p.Offset != Changes.Get("Offset")).Select(p => p.Letter + ":"));
            TextBox word = Field("word", false);
            CutButton go = Do("erase", "Erase and install", true, () => Run("Restarting", _ => new Setup(report).Restart(), () => { }));
            go.Enabled = false;
            word.TextChanged += delegate { go.Enabled = word.Text.Trim() == "ERASE"; };
            Show("Erase this disk?",
                Line("warning", "Everything on the disk \"" + disk.Name + "\" (" + Computer.Size(disk.Size) + ") will be erased for good: Windows, all programs and all files on " + drives +
                    ". This cannot be undone.", Look.RedText),
                Line("how", "The computer restarts, checks the installer and then installs by itself, which takes about 10 to 40 minutes. Keep it plugged in. Other disks stay as they are.", Look.Text),
                Line("save", "Save your work and close your programs first. To go ahead, type ERASE:", Look.Text), word,
                Row(go, Do("keep", "Keep Windows", false, () => Run("Putting everything back", _ => Changes.Undo(), () => Start(null)))));
            AcceptButton = null;
        }

        protected override void OnFormClosing(FormClosingEventArgs e)
        {
            base.OnFormClosing(e);
            if (e.CloseReason != CloseReason.UserClosing) return; // Windows is shutting down; the next start of this program tidies up
            if (work != null)
            {
                e.Cancel = true; // Cancel is on the page
            }
            else if (prepared)
            {
                e.Cancel = true;
                Run("Putting everything back", _ => Changes.Undo(), () =>
                {
                    prepared = false;
                    Close();
                });
            }
        }
    }
}
