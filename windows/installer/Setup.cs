using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Management;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Windows.Forms;
using Microsoft.Win32;

namespace ZorvakSetup
{
    /// <summary>What this computer has, and whether ZorvakOS can go on it.</summary>
    class Computer
    {
        const ulong GB = 1 << 30;
        public WindowsDisk Disk;
        public bool SecureBoot, HasNewNvidia;
        public readonly List<string> Stops = new List<string>();
        public readonly List<string> Notes = new List<string>();

        public static Computer Look()
        {
            var c = new Computer();
            if (Ask("SELECT Architecture FROM Win32_Processor", "Architecture").Any(a => Convert.ToInt32(a) != 9))
            {
                c.Stops.Add("ZorvakOS needs a 64-bit Intel or AMD processor.");
                return c;
            }
            if (!Firmware.IsUefi())
            {
                c.Stops.Add("This computer starts in the old BIOS way. ZorvakOS needs UEFI. If the computer's firmware settings offer " +
                    "UEFI, Windows has to be converted to it first (Microsoft's tool for that is MBR2GPT).");
                return c;
            }
            c.Disk = WindowsDisk.Find();
            if (!c.Disk.IsGpt || !c.Disk.IsPlain)
                c.Stops.Add("Windows is on a kind of disk this program cannot change (dynamic, Storage Spaces or MBR).");
            if (c.Disk.Size < 50 * GB)
                c.Stops.Add("The disk has " + Size(c.Disk.Size) + ". ZorvakOS needs 50 GB.");

            ulong memory = Ask("SELECT TotalPhysicalMemory FROM Win32_ComputerSystem", "TotalPhysicalMemory").Select(Convert.ToUInt64).First();
            if (memory < 7 * GB / 2) c.Stops.Add("The computer has " + Size(memory) + " of memory. ZorvakOS needs 4 GB, and 8 GB to run well.");
            else if (memory < 7 * GB) c.Notes.Add("The computer has " + Size(memory) + " of memory. ZorvakOS runs best with 8 GB, so expect it to be slow.");

            if (OnBattery()) c.Stops.Add("The computer runs on its battery. Plug in the charger.");
            if (BitLocker.IsOn()) c.Notes.Add("This disk is encrypted (BitLocker, or \"device encryption\" in Windows Home). That is paused for the next few starts, so Windows does not ask for the recovery key.");
            c.SecureBoot = Firmware.SecureBoot();
            // From the GTX 16 series on (0x1E00), the newer NVIDIA driver works.
            c.HasNewNvidia = Ask("SELECT PNPDeviceID FROM Win32_VideoController", "PNPDeviceID")
                .Select(id => Regex.Match(id as string ?? "", "VEN_10DE&DEV_([0-9A-F]{4})"))
                .Any(m => m.Success && int.Parse(m.Groups[1].Value, NumberStyles.HexNumber) >= 0x1E00);
            return c;
        }

        public static bool OnBattery()
        {
            PowerStatus power = SystemInformation.PowerStatus;
            return power.PowerLineStatus == PowerLineStatus.Offline;
        }

        public static string Size(ulong bytes)
        {
            return (bytes / (double)GB).ToString(bytes < 10 * GB ? "0.#" : "0", CultureInfo.InvariantCulture) + " GB";
        }

        static List<object> Ask(string query, string field)
        {
            using (var search = new ManagementObjectSearcher(query))
                return search.Get().Cast<ManagementObject>().Select(o => o[field]).Where(v => v != null).ToList();
        }
    }

    /// <summary>The account to make in ZorvakOS.</summary>
    class Account
    {
        public string Name, PasswordHash;

        static readonly string[] Taken = { "root", "admin", "adm", "bin", "daemon", "nobody", "wheel", "users", "sys", "mail", "games", "sshd", "sddm" };

        public static string ProblemWith(string name, string password, string again)
        {
            if (!Regex.IsMatch(name, "^[a-z][a-z0-9_-]{0,30}$")) return "The name can have small letters a to z, digits, - and _, and starts with a letter.";
            if (Taken.Contains(name)) return "This name is used by the system. Choose another one.";
            if (password.Length < 6) return "The password needs at least 6 characters.";
            // Others depend on a keyboard layout that may not be there at the sign-in screen.
            if (password.Any(ch => ch < ' ' || ch > '~')) return "Use only English letters, digits and signs in the password.";
            return password == again ? null : "The two passwords are not the same.";
        }

        public static string Suggest()
        {
            string name = Regex.Replace(Environment.UserName.ToLowerInvariant(), "[^a-z0-9_-]", "").TrimStart("0123456789_-".ToCharArray());
            return name.Length > 31 ? name.Substring(0, 31) : name;
        }
    }

    /// <summary>Remembers in the registry what was changed, so it can be undone after a power cut too.</summary>
    static class Changes
    {
        const string Place = @"SOFTWARE\ZorvakOS\Setup";

        public static bool Exist
        {
            get { using (RegistryKey key = Registry.LocalMachine.OpenSubKey(Place)) return key != null && key.GetValue("Offset") != null; }
        }

        public static ulong Get(string name)
        {
            using (RegistryKey key = Registry.LocalMachine.OpenSubKey(Place))
                return Convert.ToUInt64(key.GetValue(name, "0"), CultureInfo.InvariantCulture);
        }

        public static void Set(string name, ulong value)
        {
            using (RegistryKey key = Registry.LocalMachine.CreateSubKey(Place))
            {
                key.SetValue(name, value.ToString(CultureInfo.InvariantCulture));
                key.Flush();
            }
        }

        public static void Forget() { Registry.LocalMachine.DeleteSubKeyTree(Place, false); }

        /// <summary>Why the last try came back to Windows, or null.</summary>
        public static string LastResult()
        {
            try
            {
                Partition partition = WindowsDisk.At(Get("Offset"), Get("Size"));
                if (partition == null || partition.Letter == "") return null;
                string file = partition.Letter + @":\zorvak\result.txt";
                return File.Exists(file) ? File.ReadAllText(file).Trim() : null;
            }
            catch (IOException)
            {
                return null;
            }
        }

        /// <summary>Puts Windows back to how it was. Can be repeated if it stops halfway.</summary>
        public static void Undo()
        {
            Firmware.Remove();
            using (RegistryKey key = Registry.LocalMachine.OpenSubKey(Setup.RunOnce, true))
                if (key != null) key.DeleteValue(Setup.RunOnceName, false);
            if (Exist)
            {
                Partition partition = WindowsDisk.At(Get("Offset"), Get("Size"));
                if (partition != null) WindowsDisk.Delete(partition);
                ulong before = Get("WindowsSize");
                WindowsDisk disk = WindowsDisk.Find();
                if (disk.Windows.Size < before) disk.ResizeWindows(Math.Min(before, disk.LargestWindows()));
                if (Get("BitLockerPaused") == 1) BitLocker.Resume();
            }
            Forget();
        }
    }

    /// <summary>The work itself: make the partition, fill it, start it.</summary>
    class Setup
    {
        const ulong MB = WindowsDisk.MB, Spare = 2048 * MB;
        public const string RunOnce = @"SOFTWARE\Microsoft\Windows\CurrentVersion\RunOnce", RunOnceName = "!ZorvakOSSetup";
        readonly Action<string, int> report; // what is happening, percent

        [DllImport("kernel32.dll")]
        static extern uint SetThreadExecutionState(uint flags);

        public Setup(Action<string, int> report) { this.report = report; }

        /// <summary>Gets the installer onto the disk. Undoes everything if it fails or is cancelled.</summary>
        public void Prepare(string version, Account account, CancellationToken cancel)
        {
            SetThreadExecutionState(0x80000001); // no sleep while this runs
            try
            {
                report("Finding the newest ZorvakOS", 0);
                Release release = Release.Newest(version);
                cancel.ThrowIfCancellationRequested();
                report("Making room on the disk", 0);
                Partition partition = MakeRoom(WindowsDisk.RoundUp((ulong)release.Size) + 256 * MB);
                cancel.ThrowIfCancellationRequested();

                string root = partition.Letter + @":\";
                var clock = Stopwatch.StartNew();
                long shown = -1;
                using (var download = new DownloadStream(release, cancel))
                {
                    var iso = new IsoUnpacker(download, root, done =>
                    {
                        if (clock.ElapsedMilliseconds / 500 == shown) return;
                        shown = clock.ElapsedMilliseconds / 500;
                        report(DownloadText(done, release.Size, clock.Elapsed), (int)(done * 100 / release.Size));
                    });
                    if (iso.Run() != release.Sum) throw new SetupException("The download is damaged. Please try again.");
                    report("Finishing", 100);
                    WriteAnswers(root, iso.Sums, account, WindowsDisk.Find(), partition);
                }
            }
            catch
            {
                report("Putting everything back", 100);
                Changes.Undo();
                throw;
            }
            finally
            {
                SetThreadExecutionState(0x80000000);
            }
        }

        /// <summary>The last step in Windows. After this restart the installer erases the disk.</summary>
        public void Restart()
        {
            if (Computer.OnBattery()) throw new SetupException("The computer runs on its battery. Plug in the charger first.");
            if (Firmware.SecureBoot()) throw new SetupException("Secure Boot is on again. Turn it off first.");
            WindowsDisk disk = WindowsDisk.Find();
            Partition partition = WindowsDisk.At(Changes.Get("Offset"), Changes.Get("Size"));
            if (partition == null) throw new SetupException("The prepared installer is gone. Please begin again.");
            PauseBitLocker();
            Firmware.StartOnce(disk.NumberInTable(partition.Id), partition.Offset / disk.SectorSize, partition.Size / disk.SectorSize, partition.Id);
            // If the installer comes back to Windows, this program opens again and says why.
            using (RegistryKey key = Registry.LocalMachine.CreateSubKey(RunOnce))
                key.SetValue(RunOnceName, "\"" + Assembly.GetExecutingAssembly().Location + "\"");
            Changes.Set("Restarted", 1);
            Shutdown("/r /t 0");
        }

        public static void OpenFirmwareSettings()
        {
            PauseBitLocker();
            // On many computers the first try only makes the setting that the second one needs (error 203).
            if (TryShutdown("/r /fw /t 0") == 0) return;
            int error = TryShutdown("/r /fw /t 0");
            if (error != 0)
                throw new SetupException("This computer does not open its firmware settings from Windows (error " + error + "). Restart it and press the key for " +
                    "them right away, over and over: often F2, F10 or Delete.");
        }

        static void PauseBitLocker()
        {
            if (!BitLocker.IsOn()) return;
            BitLocker.Pause();
            Changes.Set("BitLockerPaused", 1); // also before the firmware settings, so that Undo always ends the pause
        }

        static void Shutdown(string arguments)
        {
            int error = TryShutdown(arguments);
            if (error != 0) throw new SetupException("Windows did not restart (error " + error + ").");
        }

        static int TryShutdown(string arguments)
        {
            string tool = Path.Combine(Environment.SystemDirectory, "shutdown.exe");
            using (Process process = Process.Start(new ProcessStartInfo(tool, arguments) { UseShellExecute = false, CreateNoWindow = true }))
            {
                process.WaitForExit();
                return process.ExitCode;
            }
        }

        static Partition MakeRoom(ulong size)
        {
            WindowsDisk disk = WindowsDisk.Find();
            ulong offset = disk.FindGap(size);
            ulong windows = 0;
            if (offset == 0)
            {
                ulong free = (ulong)new DriveInfo(disk.Windows.Letter).AvailableFreeSpace;
                if (free < size + Spare)
                    throw new SetupException("Drive " + disk.Windows.Letter + ": has " + Computer.Size(free) + " free, and the installer needs " +
                        Computer.Size(size + Spare) + ". Delete something or empty the recycle bin, and try again.");
                windows = (disk.Windows.Size - size) / MB * MB;
                if (windows < disk.SmallestWindows())
                    throw new SetupException("Windows cannot make room on drive " + disk.Windows.Letter + ": because some of its files cannot be moved. " +
                        "Turning off hibernation (powercfg /h off) and restarting often helps.");
                offset = WindowsDisk.RoundUp(disk.Windows.Offset + windows);
                if (offset + size > disk.Windows.End) windows -= MB;
                offset = WindowsDisk.RoundUp(disk.Windows.Offset + windows);
            }
            // First note down what is about to change, so a power cut here can be undone.
            Changes.Set("WindowsSize", disk.Windows.Size);
            Changes.Set("Size", size);
            Changes.Set("Offset", offset);
            if (windows != 0) disk.ResizeWindows(windows);
            return WindowsDisk.Create(offset, size);
        }

        static string DownloadText(long done, long all, TimeSpan time)
        {
            string text = "Downloading ZorvakOS: " + Computer.Size((ulong)done) + " of " + Computer.Size((ulong)all);
            if (time.TotalSeconds < 10 || done == 0) return text;
            double minutes = time.TotalMinutes / done * (all - done);
            return text + (minutes < 1 ? ", less than a minute left" : ", about " + Math.Ceiling(minutes) + " min left");
        }

        // Puts the unattended answers, our own start menu and the checksums beside the installer.
        static void WriteAnswers(string root, SortedDictionary<string, string> sums, Account account, WindowsDisk disk, Partition partition)
        {
            string menu = Path.Combine(root, @"EFI\BOOT\grub.cfg");
            Match own = Regex.Match(File.ReadAllText(menu), @"inst\.ks=hd:LABEL=[^:\s]+:(/[\w./-]+)");
            if (!own.Success) throw new SetupException("This installer is of an unknown kind.");
            Write(menu, Resource("grub.cfg"));
            sums.Remove("EFI/BOOT/grub.cfg");

            string[] place = Place.Here();
            Write(root + "zorvak.ks", Resource("zorvak.ks")
                .Replace("@OWN@", "/run/install/repo" + own.Groups[1].Value)
                .Replace("@LANGUAGE@", place[0]).Replace("@KEYBOARD@", place[1]).Replace("@TIMEZONE@", place[2])
                .Replace("@NAME@", account.Name).Replace("@PASSWORD@", account.PasswordHash));
            Directory.CreateDirectory(root + "zorvak");
            foreach (string script in new[] { "before.sh", "failed.sh", "first-start.sh" }) Write(root + @"zorvak\" + script, Resource(script));
            Write(root + @"zorvak\windows.conf", "SETUP_ID=" + partition.Id + "\nWINDOWS_ID=" + disk.Windows.Id +
                "\nLANGUAGE=" + place[0] + "\nKEYBOARD=\"" + place[1].Replace("'", "") + "\"\n");
            Write(root + @"zorvak\SHA256SUMS", string.Concat(sums.Select(s => s.Value + "  " + s.Key + "\n")));
        }

        static string Resource(string name)
        {
            using (var reader = new StreamReader(Assembly.GetExecutingAssembly().GetManifestResourceStream(name)))
                return reader.ReadToEnd().Replace("\r", "");
        }

        static void Write(string path, string text)
        {
            using (var file = new FileStream(path, FileMode.Create))
            {
                byte[] bytes = new UTF8Encoding(false).GetBytes(text);
                file.Write(bytes, 0, bytes.Length);
                file.Flush(true);
            }
        }
    }

    /// <summary>Language, keyboard and time zone of this Windows, in the words Linux uses.</summary>
    static class Place
    {
        [DllImport("icu.dll", CharSet = CharSet.Unicode, CallingConvention = CallingConvention.Cdecl)]
        static extern int ucal_getTimeZoneIDForWindowsID(string windows, int length, string region, StringBuilder id, int capacity, out int status);

        // Layouts whose Linux name is not simply the country. Those without Latin letters come after English,
        // so the password can be typed at the first sign-in.
        static readonly Dictionary<string, string> Keyboards = new Dictionary<string, string>
        {
            { "en-GB", "'gb'" }, { "de-DE", "'de'" }, { "de-AT", "'at'" }, { "de-CH", "'ch'" }, { "fr-FR", "'fr'" }, { "fr-BE", "'be'" },
            { "nl-BE", "'be'" }, { "fr-CH", "'ch (fr)'" }, { "fr-CA", "'ca'" }, { "es-ES", "'es'" }, { "es-MX", "'latam'" }, { "it-IT", "'it'" },
            { "pt-BR", "'br'" }, { "pt-PT", "'pt'" }, { "sv-SE", "'se'" }, { "nb-NO", "'no'" }, { "da-DK", "'dk'" }, { "fi-FI", "'fi'" },
            { "pl-PL", "'pl'" }, { "cs-CZ", "'cz'" }, { "hu-HU", "'hu'" }, { "tr-TR", "'tr'" }, { "ro-RO", "'ro'" },
            { "ru-RU", "'us','ru'" }, { "uk-UA", "'us','ua'" }, { "el-GR", "'us','gr'" }, { "he-IL", "'us','il'" }, { "fa-IR", "'us','ir'" },
            { "hi-IN", "'us','in'" }, { "th-TH", "'us','th'" },
        };

        public static string[] Here()
        {
            CultureInfo language = CultureInfo.InstalledUICulture;
            string code = Regex.IsMatch(language.Name, "^[a-z]{2}-[A-Z]{2}$") ? language.Name.Replace('-', '_') : "en_US";
            string typed = InputLanguage.DefaultInputLanguage.Culture.Name, keyboard;
            if (!Keyboards.TryGetValue(typed, out keyboard)) keyboard = typed.StartsWith("ar-") ? "'us','ara'" : "'us'";
            return new[] { code + ".UTF-8", keyboard, TimeZone() };
        }

        static string TimeZone()
        {
            try
            {
                int status;
                var id = new StringBuilder(64);
                string windows = TimeZoneInfo.Local.Id;
                int length = ucal_getTimeZoneIDForWindowsID(windows, windows.Length, RegionInfo.CurrentRegion.TwoLetterISORegionName, id, id.Capacity, out status);
                if (status <= 0 && length > 0 && Regex.IsMatch(id.ToString(), "^[A-Za-z0-9_/+-]+$")) return id.ToString();
            }
            catch (Exception problem)
            {
                if (!(problem is DllNotFoundException || problem is EntryPointNotFoundException)) throw; // Windows before 1903
            }
            return "Etc/UTC";
        }
    }
}
