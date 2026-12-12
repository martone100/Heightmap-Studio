using System;
using System.IO;
using System.Reflection;
using System.Security.Cryptography;
using System.Windows.Forms;

internal static class Installer
{
    const string Title = "Heightmap Studio";
    const string FileName = "Heightmap Studio_Windows_ALPHA_1.0_Portable.exe";

    static string CopyPayload(string path)
    {
        using (var input = Assembly.GetExecutingAssembly().GetManifestResourceStream("Studio.exe"))
        using (var output = File.Create(path)) input.CopyTo(output);
        using (var sha = SHA256.Create())
        using (var file = File.OpenRead(path)) return BitConverter.ToString(sha.ComputeHash(file)).Replace("-", "");
    }

    [STAThread]
    static int Main(string[] args)
    {
        string temp = null;
        try
        {
            bool verify = args.Length == 1 && args[0] == "--verify";
            if (!verify && MessageBox.Show("¿Instalar " + Title + " para tu usuario y crear un acceso en Inicio?", Title, MessageBoxButtons.YesNo) != DialogResult.Yes)
                return 0;
            string folder = verify ? Path.GetTempPath() : Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Programs", Title);
            Directory.CreateDirectory(folder);
            temp = Path.Combine(folder, Guid.NewGuid().ToString("N") + ".tmp");
            string actual = CopyPayload(temp);
            string expected;
            using (var r = new StreamReader(Assembly.GetExecutingAssembly().GetManifestResourceStream("sha256"))) expected = r.ReadToEnd().Trim();
            if (!String.Equals(actual, expected, StringComparison.OrdinalIgnoreCase)) throw new InvalidDataException("La comprobación SHA-256 ha fallado.");
            if (verify) return 0;
            string target = Path.Combine(folder, FileName);
            if (File.Exists(target)) File.Replace(temp, target, null); else File.Move(temp, target);
            string shortcut = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Programs), Title + ".lnk");
            Type shellType = Type.GetTypeFromProgID("WScript.Shell");
            object shell = Activator.CreateInstance(shellType);
            object link = shellType.InvokeMember("CreateShortcut", BindingFlags.InvokeMethod, null, shell, new object[]{shortcut});
            link.GetType().InvokeMember("TargetPath", BindingFlags.SetProperty, null, link, new object[]{target});
            link.GetType().InvokeMember("WorkingDirectory", BindingFlags.SetProperty, null, link, new object[]{folder});
            link.GetType().InvokeMember("Save", BindingFlags.InvokeMethod, null, link, null);
            MessageBox.Show("Instalación completada. Abre Heightmap Studio desde Inicio.", Title);
            return 0;
        }
        catch (Exception ex)
        {
            if (args.Length == 0) MessageBox.Show(ex.Message, Title, MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        }
        finally { if (temp != null && File.Exists(temp)) File.Delete(temp); }
    }
}
