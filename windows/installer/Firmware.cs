using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Text;
using Microsoft.Win32;

namespace ZorvakSetup
{
    /// <summary>The computer's start entries, kept by its UEFI firmware.</summary>
    static class Firmware
    {
        const string Global = "{8be4df61-93ca-11d2-aa0d-00e098032b8c}";
        const uint Lasting = 7; // non-volatile, for boot and runtime
        const string EntryName = "ZorvakOS Setup";
        const string Loader = @"\EFI\BOOT\BOOTX64.EFI";
        const int NotFound = 203;

        [DllImport("kernel32.dll", SetLastError = true)]
        static extern bool GetFirmwareType(out uint type);

        [DllImport("kernel32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
        static extern uint GetFirmwareEnvironmentVariableW(string name, string guid, byte[] value, uint size);

        [DllImport("kernel32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
        static extern bool SetFirmwareEnvironmentVariableExW(string name, string guid, byte[] value, uint size, uint attributes);

        [DllImport("advapi32.dll", SetLastError = true)]
        static extern bool OpenProcessToken(IntPtr process, uint access, out IntPtr token);

        [DllImport("advapi32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
        static extern bool LookupPrivilegeValueW(string system, string name, out long luid);

        [DllImport("advapi32.dll", SetLastError = true)]
        static extern bool AdjustTokenPrivileges(IntPtr token, bool disableAll, ref Privilege wanted, int size, IntPtr before, IntPtr beforeSize);

        [DllImport("kernel32.dll")]
        static extern IntPtr GetCurrentProcess();

        [StructLayout(LayoutKind.Sequential, Pack = 4)]
        struct Privilege
        {
            public int Count;
            public long Luid;
            public int Attributes;
        }

        public static bool IsUefi()
        {
            uint type;
            return GetFirmwareType(out type) && type == 2;
        }

        public static bool SecureBoot()
        {
            using (RegistryKey key = Registry.LocalMachine.OpenSubKey(@"SYSTEM\CurrentControlSet\Control\SecureBoot\State"))
                return key != null && Convert.ToInt32(key.GetValue("UEFISecureBootEnabled", 0)) == 1;
        }

        /// <summary>Makes the computer start the setup partition at its next start, and only then.</summary>
        public static void StartOnce(uint partitionNumber, ulong firstSector, ulong sectors, Guid partition)
        {
            Allow();
            Remove();
            ushort number = 0;
            while (Read(Entry(number)) != null)
                if (++number == 0x1000) throw new SetupException("This computer's list of start entries is full.");

            var path = new MemoryStream();
            var node = new BinaryWriter(path);
            node.Write(new byte[] { 4, 1, 42, 0 }); // a partition of a GPT disk
            node.Write(partitionNumber);
            node.Write(firstSector);
            node.Write(sectors);
            node.Write(partition.ToByteArray());
            node.Write(new byte[] { 2, 2 });
            byte[] file = Encoding.Unicode.GetBytes(Loader + "\0");
            node.Write(new byte[] { 4, 4 });
            node.Write((ushort)(file.Length + 4));
            node.Write(file);
            node.Write(new byte[] { 0x7f, 0xff, 4, 0 });

            var value = new MemoryStream();
            var entry = new BinaryWriter(value);
            entry.Write(1u); // active
            entry.Write((ushort)path.Length);
            entry.Write(Encoding.Unicode.GetBytes(EntryName + "\0"));
            entry.Write(path.ToArray());

            Write(Entry(number), value.ToArray());
            // Last in the usual order, because some firmware forgets entries that are not in it.
            Write("BootOrder", Pack(Order().Concat(new[] { number })));
            Write("BootNext", Pack(new[] { number }));
        }

        /// <summary>Takes away what StartOnce did. Safe to call when there is nothing.</summary>
        public static void Remove()
        {
            Allow();
            List<ushort> order = Order();
            byte[] next = Read("BootNext");
            // Not every firmware lists its entries, so look at the usual numbers too.
            foreach (ushort number in order.Concat(Enumerable.Range(0, 64).Select(n => (ushort)n)).Distinct().ToList())
            {
                byte[] entry = Read(Entry(number));
                if (entry == null || !IsOurs(entry)) continue;
                if (next != null && next.Length == 2 && BitConverter.ToUInt16(next, 0) == number) Write("BootNext", new byte[0]);
                if (order.RemoveAll(n => n == number) > 0) Write("BootOrder", Pack(order));
                Write(Entry(number), new byte[0]);
            }
        }

        static bool IsOurs(byte[] entry)
        {
            byte[] name = Encoding.Unicode.GetBytes(EntryName + "\0");
            return entry.Length > 6 + name.Length && entry.Skip(6).Take(name.Length).SequenceEqual(name);
        }

        static string Entry(ushort number) { return "Boot" + number.ToString("X4"); }

        static List<ushort> Order()
        {
            byte[] value = Read("BootOrder") ?? new byte[0];
            return Enumerable.Range(0, value.Length / 2).Select(i => BitConverter.ToUInt16(value, i * 2)).ToList();
        }

        static byte[] Pack(IEnumerable<ushort> numbers) { return numbers.SelectMany(BitConverter.GetBytes).ToArray(); }

        static byte[] Read(string name)
        {
            var value = new byte[8192];
            uint size = GetFirmwareEnvironmentVariableW(name, Global, value, (uint)value.Length);
            if (size > 0) return value.Take((int)size).ToArray();
            int error = Marshal.GetLastWin32Error();
            if (error == NotFound || error == 0) return null;
            throw new SetupException("This computer does not let Windows read its start entries.", new Win32Exception(error));
        }

        // Writes and reads back, as some firmware accepts a change and then ignores it.
        static void Write(string name, byte[] value)
        {
            bool done = SetFirmwareEnvironmentVariableExW(name, Global, value, (uint)value.Length, Lasting);
            int error = Marshal.GetLastWin32Error();
            if (!done && value.Length == 0 && error == NotFound) return;
            if (!done || !(Read(name) ?? new byte[0]).SequenceEqual(value))
                throw new SetupException("This computer does not let Windows change what it starts.", new Win32Exception(error));
        }

        static void Allow()
        {
            IntPtr token;
            var wanted = new Privilege { Count = 1, Attributes = 2 };
            if (!OpenProcessToken(GetCurrentProcess(), 0x28, out token) ||
                !LookupPrivilegeValueW(null, "SeSystemEnvironmentPrivilege", out wanted.Luid) ||
                !AdjustTokenPrivileges(token, false, ref wanted, 0, IntPtr.Zero, IntPtr.Zero) || Marshal.GetLastWin32Error() != 0)
                throw new SetupException("Windows does not let this program change what the computer starts. Run it as an administrator.",
                    new Win32Exception(Marshal.GetLastWin32Error()));
        }
    }
}
