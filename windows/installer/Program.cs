// ZorvakOS Setup for Windows: installs ZorvakOS without a USB drive.
// It makes a small partition, puts the installer there and starts it once.
// Nothing is erased in Windows; that happens after the restart (setup/before.sh).
using System;
using System.Reflection;
using System.Runtime.Versioning;
using System.Threading;
using System.Windows.Forms;

[assembly: AssemblyTitle("ZorvakOS Setup")]
[assembly: AssemblyProduct("ZorvakOS Setup")]
[assembly: AssemblyVersion("1.0.0.0")]
[assembly: TargetFramework(".NETFramework,Version=v4.7.2")]

namespace ZorvakSetup
{
    /// <summary>A problem to show to the person as it is.</summary>
    class SetupException : Exception
    {
        public SetupException(string message, Exception inner = null) : base(message, inner) { }
    }

    static class Program
    {
        [STAThread]
        static int Main()
        {
            bool first;
            using (new Mutex(true, @"Global\ZorvakOSSetup", out first))
            {
                Application.EnableVisualStyles();
                Application.SetCompatibleTextRenderingDefault(false);
                if (!first)
                {
                    MessageBox.Show("ZorvakOS Setup is already open.", "ZorvakOS Setup");
                    return 1;
                }
                Application.Run(new SetupWindow());
                return 0;
            }
        }
    }
}
