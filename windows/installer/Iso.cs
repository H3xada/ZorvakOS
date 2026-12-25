using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using System.Text;

namespace ZorvakSetup
{
    /// <summary>
    /// Unpacks an installer ISO while it is still arriving, so it never needs space for a second copy.
    /// This works because the ISO has all its folders before the first file.
    /// </summary>
    class IsoUnpacker
    {
        const int Sector = 2048;
        const int MaxHead = 32 << 20;

        class Entry
        {
            public string Path;
            public long Start, Size;
        }

        readonly Stream source;
        readonly string target;
        readonly Action<long> progress;
        readonly SHA256 whole = SHA256.Create();
        readonly byte[] buffer = new byte[1 << 20];
        readonly List<Entry> files = new List<Entry>();
        byte[] head = new byte[0];
        long position;

        /// <summary>SHA-256 of each unpacked file, by its path with forward slashes.</summary>
        public readonly SortedDictionary<string, string> Sums = new SortedDictionary<string, string>(StringComparer.Ordinal);

        public IsoUnpacker(Stream source, string target, Action<long> progress)
        {
            this.source = source;
            this.target = target;
            this.progress = progress;
        }

        /// <summary>Unpacks everything and returns the SHA-256 of the whole ISO.</summary>
        public string Run()
        {
            byte[] volume = Head(16 * Sector, Sector);
            if (Encoding.ASCII.GetString(volume, 1, 5) != "CD001" || volume[0] != 1)
                throw new SetupException("This is not a ZorvakOS installer.");
            ReadFolder(BitConverter.ToUInt32(volume, 156 + 2), BitConverter.ToUInt32(volume, 156 + 10), "", 0);

            var written = new Dictionary<long, string>();
            foreach (Entry file in files.OrderBy(f => f.Start).ThenBy(f => f.Size))
            {
                string path = System.IO.Path.Combine(target, file.Path.Replace('/', System.IO.Path.DirectorySeparatorChar));
                Directory.CreateDirectory(System.IO.Path.GetDirectoryName(path));
                string twin;
                if (file.Size > 0 && written.TryGetValue(file.Start, out twin))
                {
                    File.Copy(System.IO.Path.Combine(target, twin), path, true);
                    Sums[file.Path] = Sums[twin];
                    continue;
                }
                using (var output = new FileStream(path, FileMode.Create, FileAccess.Write, FileShare.None, 1 << 16))
                using (SHA256 sum = SHA256.Create())
                {
                    if (file.Size > 0)
                    {
                        if (file.Start < position) throw new SetupException("The installer's contents are in an unknown order.");
                        Pass(file.Start - position, null, null);
                        Pass(file.Size, output, sum);
                        written[file.Start] = file.Path;
                    }
                    sum.TransformFinalBlock(buffer, 0, 0);
                    Sums[file.Path] = Hex(sum.Hash);
                    output.Flush(true);
                }
            }
            while (Pass(buffer.Length, null, null, true)) { }
            whole.TransformFinalBlock(buffer, 0, 0);
            return Hex(whole.Hash);
        }

        public static string Hex(byte[] bytes)
        {
            return BitConverter.ToString(bytes).Replace("-", "").ToLowerInvariant();
        }

        // Moves COUNT bytes from the source to a file; false when the source ended and MAYEND allows that.
        bool Pass(long count, Stream output, HashAlgorithm sum, bool mayEnd = false)
        {
            while (count > 0)
            {
                int got;
                if (position < head.Length)
                {
                    got = (int)Math.Min(Math.Min(count, buffer.Length), head.Length - position);
                    Buffer.BlockCopy(head, (int)position, buffer, 0, got);
                }
                else
                {
                    got = source.Read(buffer, 0, (int)Math.Min(count, buffer.Length));
                }
                if (got <= 0)
                {
                    if (!mayEnd) throw new SetupException("The installer is incomplete.");
                    return false;
                }
                whole.TransformBlock(buffer, 0, got, null, 0);
                if (sum != null) sum.TransformBlock(buffer, 0, got, null, 0);
                if (output != null) output.Write(buffer, 0, got);
                position += got;
                count -= got;
                progress(position);
            }
            return true;
        }

        byte[] Head(long start, long size)
        {
            if (start + size > MaxHead) throw new SetupException("The installer's folders are in an unknown place.");
            if (start + size > head.Length)
            {
                int have = head.Length;
                Array.Resize(ref head, (int)Math.Min(MaxHead, Math.Max(start + size, 1 << 20)));
                while (have < head.Length)
                {
                    int got = source.Read(head, have, head.Length - have);
                    if (got <= 0) break;
                    have += got;
                }
                Array.Resize(ref head, have);
                if (start + size > have) throw new SetupException("The installer is incomplete.");
            }
            var part = new byte[size];
            Buffer.BlockCopy(head, (int)start, part, 0, (int)size);
            return part;
        }

        void ReadFolder(long sector, long size, string path, int depth)
        {
            if (depth > 16) throw new SetupException("The installer's folders are damaged.");
            byte[] data = Head(sector * Sector, size);
            for (int at = 0; at < data.Length;)
            {
                int length = data[at];
                if (length == 0)
                {
                    at = (at / Sector + 1) * Sector;
                    continue;
                }
                int nameLength = data[at + 32];
                bool self = nameLength == 1 && data[at + 33] <= 1; // "." and ".."
                if (!self)
                {
                    var name = new StringBuilder();
                    int extra = at + 33 + nameLength + (nameLength % 2 == 0 ? 1 : 0);
                    ReadLongName(data, extra, at + length, name, 0);
                    if (name.Length == 0) name.Append(Encoding.ASCII.GetString(data, at + 33, nameLength).Split(';')[0]);
                    string full = path + name;
                    if (name.ToString() == ".." || name.ToString().IndexOfAny(new[] { '/', '\\', ':' }) >= 0)
                        throw new SetupException("The installer has a file with a bad name.");
                    long start = BitConverter.ToUInt32(data, at + 2), bytes = BitConverter.ToUInt32(data, at + 10);
                    int flags = data[at + 25];
                    if ((flags & 0x80) != 0) throw new SetupException("The installer has a file that is too big.");
                    if ((flags & 2) != 0) ReadFolder(start, bytes, full + "/", depth + 1);
                    else if (Needed(full)) files.Add(new Entry { Path = full, Start = start * Sector, Size = bytes });
                }
                at += length;
            }
        }

        // The rest is only for starting from a disc or on old BIOS computers.
        static bool Needed(string path)
        {
            return !path.StartsWith("boot/") && path != "images/eltorito.img" && path != "images/efiboot.img";
        }

        // Long names are in Rock Ridge "NM" fields, which can go on elsewhere ("CE").
        void ReadLongName(byte[] data, int at, int end, StringBuilder name, int depth)
        {
            while (at + 4 <= end)
            {
                int length = data[at + 2];
                if (length < 4 || at + length > end) return;
                string kind = Encoding.ASCII.GetString(data, at, 2);
                if (kind == "NM") name.Append(Encoding.UTF8.GetString(data, at + 5, length - 5));
                if (kind == "SL") throw new SetupException("The installer has a link, which cannot be copied.");
                if (kind == "CE" && depth < 8)
                {
                    long from = (long)BitConverter.ToUInt32(data, at + 4) * Sector + BitConverter.ToUInt32(data, at + 12);
                    byte[] more = Head(from, BitConverter.ToUInt32(data, at + 20));
                    ReadLongName(more, 0, more.Length, name, depth + 1);
                }
                at += length;
            }
        }
    }
}
