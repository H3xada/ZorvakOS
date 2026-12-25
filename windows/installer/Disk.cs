using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Management;
using System.Runtime.InteropServices;
using System.Threading;
using Microsoft.Win32.SafeHandles;

namespace ZorvakSetup
{
    class Partition
    {
        public uint Number;
        public ulong Offset, Size;
        public Guid Id;
        public string Type, Letter; // Letter is "C" or ""
        public ManagementObject Object;
        public ulong End { get { return Offset + Size; } }
    }

    /// <summary>The disk Windows is on, through the same Windows service that Disk Management uses.</summary>
    class WindowsDisk
    {
        public const ulong MB = 1 << 20;
        public const string Label = "ZORVAKSETUP";
        const string Dynamic = "{5808c8aa-7e8f-42e0-85d2-e1e90434cfb3}";
        const string Storage = @"\\.\root\Microsoft\Windows\Storage";

        public uint Number;
        public string Name;
        public ulong Size, SectorSize;
        public bool IsGpt, IsPlain;
        public List<Partition> Partitions;
        public Partition Windows;

        public static WindowsDisk Find()
        {
            string letter = Environment.GetFolderPath(Environment.SpecialFolder.Windows).Substring(0, 1).ToUpperInvariant();
            List<ManagementObject> all = Query("SELECT * FROM MSFT_Partition");
            ManagementObject system = all.FirstOrDefault(p => LetterOf(p) == letter);
            if (system == null) throw new SetupException("The disk Windows is on could not be found.");
            var disk = new WindowsDisk { Number = (uint)system["DiskNumber"] };
            ManagementObject info = Query("SELECT * FROM MSFT_Disk WHERE Number = " + disk.Number).First();
            disk.Name = ((string)info["FriendlyName"] ?? "Disk").Trim();
            disk.Size = (ulong)info["Size"];
            disk.SectorSize = Convert.ToUInt64(info["LogicalSectorSize"]);
            disk.IsGpt = Convert.ToInt32(info["PartitionStyle"]) == 2;
            disk.Partitions = all.Where(p => (uint)p["DiskNumber"] == disk.Number).Select(Describe).OrderBy(p => p.Offset).ToList();
            disk.Windows = disk.Partitions.First(p => p.Letter == letter);
            // Storage Spaces and dynamic disks spread over several disks; leave those alone.
            disk.IsPlain = Convert.ToInt32(info["BusType"]) != 16 && disk.Partitions.All(p => p.Type != Dynamic);
            return disk;
        }

        /// <summary>The start of a free gap of this size, or 0.</summary>
        public ulong FindGap(ulong size)
        {
            ulong from = MB;
            foreach (Partition p in Partitions)
            {
                if (p.Offset > from && p.Offset - from >= size) return from;
                from = Math.Max(from, RoundUp(p.End));
            }
            return Size - 2 * MB > from && Size - 2 * MB - from >= size ? from : 0;
        }

        /// <summary>How small Windows can make its own partition now.</summary>
        public ulong SmallestWindows()
        {
            return (ulong)Call(Windows.Object, "GetSupportedSize", null)["SizeMin"];
        }

        public ulong LargestWindows()
        {
            return (ulong)Call(Windows.Object, "GetSupportedSize", null)["SizeMax"];
        }

        public void ResizeWindows(ulong size)
        {
            Call(Windows.Object, "Resize", new Dictionary<string, object> { { "Size", size } });
        }

        /// <summary>Makes and formats the setup partition; the result has a drive letter.</summary>
        public static Partition Create(ulong offset, ulong size)
        {
            ManagementObject disk = Query("SELECT * FROM MSFT_Disk WHERE Number = " + Find().Number).First();
            Call(disk, "CreatePartition", new Dictionary<string, object>
            {
                { "Size", size }, { "Offset", offset }, { "AssignDriveLetter", false },
                { "GptType", "{ebd0a0a2-b9e5-4433-87c0-68b6b72699c7}" },
            });
            Partition made = Wait(() => At(offset, size));
            ManagementObject volume = Wait(() => made.Object.GetRelated("MSFT_Volume").Cast<ManagementObject>().FirstOrDefault());
            Call(volume, "Format", new Dictionary<string, object>
            {
                { "FileSystem", "FAT32" }, { "FileSystemLabel", Label }, { "Full", false }, { "Force", true },
            });
            Call(made.Object, "AddAccessPath", new Dictionary<string, object> { { "AssignDriveLetter", true } });
            return Wait(() =>
            {
                Partition now = At(offset, size);
                return now != null && now.Letter != "" && Directory.Exists(now.Letter + @":\") ? now : null;
            });
        }

        /// <summary>The partition at exactly this place, on the Windows disk.</summary>
        public static Partition At(ulong offset, ulong size)
        {
            return Find().Partitions.FirstOrDefault(p => p.Offset == offset && p.Size == size && p.Letter != Find().Windows.Letter);
        }

        [DllImport("kernel32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
        static extern SafeFileHandle CreateFileW(string name, uint access, uint share, IntPtr security, uint creation, uint flags, IntPtr template);

        /// <summary>
        /// The partition's place in the table on the disk, which is what the firmware goes by. Windows numbers
        /// new partitions differently until its next start.
        /// </summary>
        public uint NumberInTable(Guid partition)
        {
            const uint Read = 0x80000000, ShareAll = 3, Existing = 3;
            using (SafeFileHandle handle = CreateFileW(@"\\.\PhysicalDrive" + Number, Read, ShareAll, IntPtr.Zero, Existing, 0, IntPtr.Zero))
            {
                if (handle.IsInvalid) throw new SetupException("The disk's partition table could not be read.", new System.ComponentModel.Win32Exception());
                using (var disk = new FileStream(handle, FileAccess.Read, (int)SectorSize))
                {
                    byte[] header = ReadAt(disk, SectorSize, (int)SectorSize);
                    ulong table = BitConverter.ToUInt64(header, 72) * SectorSize;
                    uint count = BitConverter.ToUInt32(header, 80), size = BitConverter.ToUInt32(header, 84);
                    if (System.Text.Encoding.ASCII.GetString(header, 0, 8) == "EFI PART" && count <= 1024 && size >= 128 && size <= 4096)
                    {
                        byte[] entries = ReadAt(disk, table, (int)((count * size + SectorSize - 1) / SectorSize * SectorSize));
                        byte[] id = partition.ToByteArray();
                        for (uint i = 0; i < count; i++)
                            if (entries.Skip((int)(i * size) + 16).Take(16).SequenceEqual(id)) return i + 1;
                    }
                }
            }
            throw new SetupException("The prepared installer is not in the disk's partition table. Please begin again.");
        }

        static byte[] ReadAt(FileStream disk, ulong place, int size)
        {
            var data = new byte[size];
            disk.Position = (long)place;
            for (int have = 0; have < size;)
            {
                int got = disk.Read(data, have, size - have);
                if (got <= 0) throw new IOException("The disk ended early.");
                have += got;
            }
            return data;
        }

        public static void Delete(Partition partition)
        {
            Call(partition.Object, "DeleteObject", null);
        }

        public static ulong RoundUp(ulong size) { return (size + MB - 1) / MB * MB; }

        static Partition Describe(ManagementObject p)
        {
            Guid id;
            Guid.TryParse(p["Guid"] as string, out id);
            return new Partition
            {
                Number = (uint)p["PartitionNumber"], Offset = (ulong)p["Offset"], Size = (ulong)p["Size"], Id = id,
                Type = (p["GptType"] as string ?? "").ToLowerInvariant(), Letter = LetterOf(p), Object = p,
            };
        }

        static string LetterOf(ManagementObject p)
        {
            char letter = Convert.ToChar(p["DriveLetter"] ?? '\0');
            return letter == '\0' ? "" : letter.ToString().ToUpperInvariant();
        }

        static List<ManagementObject> Query(string query)
        {
            using (var search = new ManagementObjectSearcher(Storage, query))
                return search.Get().Cast<ManagementObject>().ToList();
        }

        static ManagementBaseObject Call(ManagementObject target, string method, Dictionary<string, object> values)
        {
            ManagementBaseObject input = target.GetMethodParameters(method);
            if (values != null)
                foreach (var value in values) input[value.Key] = value.Value;
            ManagementBaseObject output = target.InvokeMethod(method, input, null);
            uint result = Convert.ToUInt32(output["ReturnValue"]);
            if (result != 0)
                throw new SetupException("Windows could not change the disk (" + method + ", error " + result + "). " +
                    "Restart Windows, check drive C: for errors, and try again.");
            return output;
        }

        static T Wait<T>(Func<T> find) where T : class
        {
            for (int i = 0; i < 30; i++)
            {
                T found = find();
                if (found != null) return found;
                Thread.Sleep(1000);
            }
            throw new SetupException("Windows did not finish preparing the disk. Restart Windows and try again.");
        }
    }

    /// <summary>
    /// BitLocker asks for its recovery key when the way a computer starts has changed. Pausing it for a few
    /// starts avoids that; Windows turns it on again by itself after them.
    /// </summary>
    static class BitLocker
    {
        const uint Starts = 3;

        public static bool IsOn()
        {
            ManagementObject volume = Volume();
            return volume != null && Convert.ToInt32(volume["ProtectionStatus"]) == 1;
        }

        public static void Pause() { Set("DisableKeyProtectors", Starts); }

        /// <summary>
        /// Ends the pause, and makes sure of it: right after a start of Windows, its BitLocker service may not
        /// answer yet or may still be counting that start. If all fails, Windows ends the pause by itself.
        /// </summary>
        public static void Resume()
        {
            for (int tries = 0, good = 0; tries < 20 && good < 3; tries++)
            {
                if (IsOn()) good++;
                else
                {
                    good = 0;
                    try { Set("EnableKeyProtectors", null); }
                    catch (SetupException) { } // not ready yet
                }
                Thread.Sleep(2000);
            }
        }

        static void Set(string method, uint? starts)
        {
            ManagementObject volume = Volume();
            if (volume == null) return;
            ManagementBaseObject input = volume.GetMethodParameters(method);
            if (starts != null) input["DisableCount"] = starts;
            uint result = Convert.ToUInt32(volume.InvokeMethod(method, input, null)["ReturnValue"]);
            if (result != 0) throw new SetupException("BitLocker could not be " + (starts != null ? "paused" : "turned on again") + " (error " + result.ToString("X8") + ").");
        }

        static ManagementObject Volume()
        {
            string drive = Environment.GetFolderPath(Environment.SpecialFolder.Windows).Substring(0, 2);
            try
            {
                using (var search = new ManagementObjectSearcher(@"\\.\root\cimv2\Security\MicrosoftVolumeEncryption",
                    "SELECT * FROM Win32_EncryptableVolume WHERE DriveLetter = '" + drive + "'"))
                    return search.Get().Cast<ManagementObject>().FirstOrDefault();
            }
            catch (ManagementException)
            {
                return null; // Windows without BitLocker
            }
        }
    }
}
