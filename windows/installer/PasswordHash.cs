using System;
using System.Collections.Generic;
using System.Security.Cryptography;
using System.Text;

namespace ZorvakSetup
{
    /// <summary>The "$6$" password hash (SHA-512 crypt) that Linux keeps in place of a password.</summary>
    static class PasswordHash
    {
        const string Letters = "./0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz";
        const int Rounds = 5000;

        public static string Make(string password)
        {
            var random = new byte[16];
            using (var source = RandomNumberGenerator.Create()) source.GetBytes(random);
            var salt = new StringBuilder();
            foreach (byte b in random) salt.Append(Letters[b & 63]);
            return Make(password, salt.ToString());
        }

        // https://www.akkadia.org/drepper/SHA-crypt.txt
        public static string Make(string password, string saltText)
        {
            byte[] key = Encoding.UTF8.GetBytes(password), salt = Encoding.ASCII.GetBytes(saltText);
            using (SHA512 sha = SHA512.Create())
            {
                var data = new List<byte>();
                data.AddRange(key);
                data.AddRange(salt);
                data.AddRange(key);
                byte[] b = sha.ComputeHash(data.ToArray());

                data.Clear();
                data.AddRange(key);
                data.AddRange(salt);
                data.AddRange(Repeat(b, key.Length));
                for (int n = key.Length; n > 0; n >>= 1) data.AddRange((n & 1) != 0 ? b : key);
                byte[] a = sha.ComputeHash(data.ToArray());

                data.Clear();
                for (int i = 0; i < key.Length; i++) data.AddRange(key);
                byte[] p = Repeat(sha.ComputeHash(data.ToArray()), key.Length);

                data.Clear();
                for (int i = 0; i < 16 + a[0]; i++) data.AddRange(salt);
                byte[] s = Repeat(sha.ComputeHash(data.ToArray()), salt.Length);

                for (int round = 0; round < Rounds; round++)
                {
                    data.Clear();
                    data.AddRange(round % 2 != 0 ? p : a);
                    if (round % 3 != 0) data.AddRange(s);
                    if (round % 7 != 0) data.AddRange(p);
                    data.AddRange(round % 2 != 0 ? a : p);
                    a = sha.ComputeHash(data.ToArray());
                }

                var text = new StringBuilder("$6$" + saltText + "$");
                int x = 0, y = 21, z = 42;
                for (int i = 0; i < 21; i++)
                {
                    Append(text, a[x] << 16 | a[y] << 8 | a[z], 4);
                    int next = y + 1;
                    y = z + 1;
                    z = x + 1;
                    x = next;
                }
                Append(text, a[63], 2);
                return text.ToString();
            }
        }

        static byte[] Repeat(byte[] block, int length)
        {
            var result = new byte[length];
            for (int i = 0; i < length; i++) result[i] = block[i % block.Length];
            return result;
        }

        static void Append(StringBuilder text, int value, int count)
        {
            for (; count > 0; count--, value >>= 6) text.Append(Letters[value & 63]);
        }
    }
}
