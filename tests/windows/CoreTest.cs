// Checks the parts of ZorvakOS Setup that also run on Linux:
// CoreTest.exe unpack ISO FOLDER   prints the ISO's SHA-256, then each file's
// CoreTest.exe hash PASSWORD SALT  prints the password hash
using System;
using System.IO;
using ZorvakSetup;

static class CoreTest
{
    static void Main(string[] args)
    {
        if (args[0] == "hash")
        {
            Console.WriteLine(PasswordHash.Make(args[1], args[2]));
            return;
        }
        using (FileStream iso = File.OpenRead(args[1]))
        {
            var unpacker = new IsoUnpacker(iso, args[2], _ => { });
            Console.WriteLine(unpacker.Run());
            foreach (var sum in unpacker.Sums) Console.WriteLine(sum.Value + "  " + sum.Key);
        }
    }
}
