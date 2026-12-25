using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Net;
using System.Text.RegularExpressions;
using System.Threading;

namespace ZorvakSetup
{
    /// <summary>One published installer: its parts in order and the SHA-256 of all of them together.</summary>
    class Release
    {
        public string Sum;
        public readonly List<KeyValuePair<string, long>> Parts = new List<KeyValuePair<string, long>>();
        public long Size { get { return Parts.Sum(p => p.Value); } }

        // The feed of the releases page: GitHub's API allows only 60 questions an hour for one internet address,
        // and many homes share theirs with others.
        const string Page = "https://github.com/H3xada/ZorvakOS/releases";
        const int LastUntested = 7; // installers up to this number were published without a test install

        /// <summary>Finds the newest complete installer for "zorvakos" or "zorvakos-nvidia".</summary>
        public static Release Newest(string version)
        {
            string feed;
            try
            {
                using (var response = Request(Page + ".atom", 0).GetResponse())
                using (var reader = new StreamReader(response.GetResponseStream()))
                    feed = reader.ReadToEnd();
                foreach (Match entry in Regex.Matches(feed, "<entry>.*?</entry>", RegexOptions.Singleline)) // newest first
                {
                    Match tag = Regex.Match(entry.Value, "<id>[^<]*/(" + version + @"-installer-(\d{1,9}))</id>");
                    Match sum = Regex.Match(entry.Value, "SHA-256: ([0-9a-f]{64})");
                    if (!tag.Success || !sum.Success || int.Parse(tag.Groups[2].Value) <= LastUntested) continue;
                    var release = new Release { Sum = sum.Groups[1].Value };
                    if (release.FindParts(Page + "/download/" + tag.Groups[1].Value + "/ZorvakOS.iso.")) return release;
                }
            }
            catch (WebException problem)
            {
                throw new SetupException("The list of installers could not be loaded. Check the internet connection and try again.", problem);
            }
            throw new SetupException("There is no finished installer for this computer's graphics yet.");
        }

        // The ISO itself says how big it is, so one that is still being uploaded is noticed here.
        bool FindParts(string address)
        {
            var volume = new byte[2048];
            long partSize = SizeOf(address + "00", 32768, volume);
            if (partSize == 0 || BitConverter.ToUInt32(volume, 0) != 0x30444301 /* 1, "CD0" */) return false;
            long all = BitConverter.ToUInt32(volume, 80) * 2048L;
            int count = (int)((all + partSize - 1) / partSize);
            for (int i = 0; i < count; i++)
                Parts.Add(new KeyValuePair<string, long>(address + i.ToString("00"), Math.Min(partSize, all - i * partSize)));
            return SizeOf(Parts.Last().Key, 0, new byte[1]) == Parts.Last().Value;
        }

        // The size of a file, or 0 if it is not there; also reads a few bytes of it.
        static long SizeOf(string address, long from, byte[] into)
        {
            HttpWebRequest request = Request(address, 0);
            request.AddRange(from, from + into.Length - 1);
            try
            {
                using (var response = (HttpWebResponse)request.GetResponse())
                using (Stream body = response.GetResponseStream())
                {
                    for (int have = 0, got; have < into.Length; have += got)
                        if ((got = body.Read(into, have, into.Length - have)) <= 0) return 0;
                    Match size = Regex.Match(response.Headers["Content-Range"] ?? "", @"/(\d+)$");
                    return size.Success ? long.Parse(size.Groups[1].Value) : 0;
                }
            }
            catch (WebException problem)
            {
                var answer = problem.Response as HttpWebResponse;
                if (answer != null && answer.StatusCode == HttpStatusCode.NotFound) return 0;
                throw;
            }
        }

        public static HttpWebRequest Request(string url, long from)
        {
            ServicePointManager.SecurityProtocol |= SecurityProtocolType.Tls12;
            var request = (HttpWebRequest)WebRequest.Create(url);
            request.UserAgent = "ZorvakOS-Setup";
            request.Timeout = request.ReadWriteTimeout = 30000;
            if (from > 0) request.AddRange(from);
            return request;
        }
    }

    /// <summary>The parts of a release as one stream. It goes on by itself after the connection was lost.</summary>
    class DownloadStream : Stream
    {
        static readonly TimeSpan GiveUp = TimeSpan.FromMinutes(10);
        readonly Release release;
        readonly CancellationToken cancel;
        int part;
        long inPart;
        HttpWebResponse response;
        Stream body;

        public DownloadStream(Release release, CancellationToken cancel)
        {
            this.release = release;
            this.cancel = cancel;
        }

        public override int Read(byte[] buffer, int offset, int count)
        {
            DateTime since = DateTime.UtcNow;
            while (part < release.Parts.Count)
            {
                cancel.ThrowIfCancellationRequested();
                long size = release.Parts[part].Value;
                if (inPart == size)
                {
                    Disconnect();
                    part++;
                    inPart = 0;
                    continue;
                }
                try
                {
                    if (body == null)
                    {
                        response = (HttpWebResponse)Release.Request(release.Parts[part].Key, inPart).GetResponse();
                        if (inPart > 0 && response.StatusCode != HttpStatusCode.PartialContent)
                            throw new IOException("The server does not continue downloads.");
                        body = response.GetResponseStream();
                    }
                    int got = body.Read(buffer, offset, (int)Math.Min(count, size - inPart));
                    if (got <= 0) throw new IOException("The connection ended early.");
                    inPart += got;
                    return got;
                }
                catch (Exception problem)
                {
                    if (!(problem is IOException || problem is WebException)) throw;
                    Disconnect();
                    if (DateTime.UtcNow - since > GiveUp)
                        throw new SetupException("The download stopped and could not continue. Check the internet connection and try again.", problem);
                    cancel.WaitHandle.WaitOne(3000);
                }
            }
            return 0;
        }

        void Disconnect()
        {
            // Close the response first: closing the body alone would read it to its end.
            if (response != null) response.Close();
            response = null;
            body = null;
        }

        protected override void Dispose(bool disposing)
        {
            Disconnect();
            base.Dispose(disposing);
        }

        public override bool CanRead { get { return true; } }
        public override bool CanSeek { get { return false; } }
        public override bool CanWrite { get { return false; } }
        public override long Length { get { return release.Size; } }
        public override long Position { get { throw new NotSupportedException(); } set { throw new NotSupportedException(); } }
        public override void Flush() { }
        public override long Seek(long offset, SeekOrigin origin) { throw new NotSupportedException(); }
        public override void SetLength(long value) { throw new NotSupportedException(); }
        public override void Write(byte[] buffer, int offset, int count) { throw new NotSupportedException(); }
    }
}
