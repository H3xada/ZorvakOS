using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Net;
using System.Text.RegularExpressions;
using System.Threading;
using System.Web.Script.Serialization;

namespace ZorvakSetup
{
    /// <summary>One published installer: its parts in order and the SHA-256 of all of them together.</summary>
    class Release
    {
        public string Name, Sum;
        public readonly List<KeyValuePair<string, long>> Parts = new List<KeyValuePair<string, long>>();
        public long Size { get { return Parts.Sum(p => p.Value); } }

        const string List = "https://api.github.com/repos/H3xada/ZorvakOS/releases?per_page=100";
        const int LastUntested = 7; // installers up to this number were published without a test install

        /// <summary>Finds the newest installer for "zorvakos" or "zorvakos-nvidia".</summary>
        public static Release Newest(string version)
        {
            string text;
            try
            {
                using (var response = Request(List, 0).GetResponse())
                using (var reader = new StreamReader(response.GetResponseStream()))
                    text = reader.ReadToEnd();
            }
            catch (WebException problem)
            {
                throw new SetupException("The list of installers could not be loaded. Check the internet connection and try again.", problem);
            }
            var json = new JavaScriptSerializer { MaxJsonLength = 64 << 20 };
            foreach (var item in json.Deserialize<List<Dictionary<string, object>>>(text)) // newest first
            {
                Match number = Regex.Match((string)item["tag_name"], "^" + version + @"-installer-(\d{1,9})$");
                if (!number.Success || int.Parse(number.Groups[1].Value) <= LastUntested) continue;
                Match sum = Regex.Match(item["body"] as string ?? "", "SHA-256: ([0-9a-f]{64})");
                var release = new Release { Name = (string)item["name"], Sum = sum.Groups[1].Value };
                var parts = ((System.Collections.IEnumerable)item["assets"]).Cast<Dictionary<string, object>>()
                    .Where(a => Regex.IsMatch((string)a["name"], @"^ZorvakOS\.iso\.\d\d$"))
                    .OrderBy(a => (string)a["name"], StringComparer.Ordinal).ToList();
                for (int i = 0; i < parts.Count; i++)
                {
                    if ((string)parts[i]["name"] != "ZorvakOS.iso." + i.ToString("00")) parts.Clear();
                    else release.Parts.Add(new KeyValuePair<string, long>((string)parts[i]["browser_download_url"], Convert.ToInt64(parts[i]["size"])));
                }
                // One that is still being uploaded has no parts, or only some; its checksum then fails.
                if (sum.Success && parts.Count > 0) return release;
            }
            throw new SetupException("There is no finished installer for this computer's graphics yet.");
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
