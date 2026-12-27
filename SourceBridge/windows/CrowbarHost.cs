// Small 32-bit host for the local Crowbar 0.74 managed assembly.
// No command line support, UI automation, or writes to Crowbar preferences are needed.
using System;
using System.ComponentModel;
using System.IO;
using System.Reflection;
using System.Text;
using System.Threading;

[assembly: AssemblyProduct("Source Bridge with Crowbar")]
[assembly: AssemblyVersion("0.74.0.0")]

internal static class CrowbarHost
{
    const BindingFlags All = BindingFlags.NonPublic | BindingFlags.Public |
                             BindingFlags.Instance | BindingFlags.Static;

    static void Set(object target, string name, object value)
    {
        PropertyInfo p = target.GetType().GetProperty(name, All);
        if (p == null) throw new MissingMemberException("Crowbar setting " + name);
        if (p.PropertyType.IsEnum) value = Enum.Parse(p.PropertyType, (string)value);
        p.SetValue(target, value, null);
    }

    static int Run(string[] args)
    {
        if (args.Length != 3) throw new ArgumentException(
            "Usage: CrowbarHost.exe Crowbar.exe input.mdl empty-output-folder");
        string model = Path.GetFullPath(args[1]);
        string output = Path.GetFullPath(args[2]);
        if (!File.Exists(model) || !String.Equals(Path.GetExtension(model), ".mdl",
                StringComparison.OrdinalIgnoreCase)) throw new FileNotFoundException(model);
        Directory.CreateDirectory(output);
        if (Directory.GetFileSystemEntries(output).Length != 0)
            throw new IOException("Choose an empty decompile directory.");

        Assembly asm = Assembly.LoadFrom(Path.GetFullPath(args[0]));
        Type main = asm.GetType("Crowbar.Main", true);
        AppDomain.CurrentDomain.AssemblyResolve += (ResolveEventHandler)Delegate.CreateDelegate(
            typeof(ResolveEventHandler), main.GetMethod("ResolveAssemblies", All));

        // Construct fresh, process-local settings. App.Init/Dispose load or save the
        // GUI profile and should never run inside this isolated worker.
        Type appClass = asm.GetType("Crowbar.App", true);
        object app = Activator.CreateInstance(appClass);
        main.GetField("TheApp", All).SetValue(null, app);
        object settings = Activator.CreateInstance(asm.GetType("Crowbar.AppSettings", true));
        appClass.GetField("theSettings", All).SetValue(app, settings);
        Set(settings, "DecompileMdlPathFileName", model);
        Set(settings, "DecompileMode", "File");
        Set(settings, "DecompileOutputFolderOption", "WorkFolder");
        Set(settings, "DecompileOutputFullPath", output);
        foreach (string part in new[] { "QcFile", "ReferenceMeshSmdFile",
                 "BoneAnimationSmdFiles", "BoneAnimationPlaceInSubfolder",
                 "VertexAnimationVtaFile", "PhysicsMeshSmdFile", "LodMeshSmdFiles",
                 "ProceduralBonesVrdFile", "LogFile" })
            Set(settings, "Decompile" + part + "IsChecked", true);
        // The caller already creates a separate output directory per model.
        foreach (string part in new[] { "FolderForEachModel", "GroupIntoQciFiles",
                 "DebugInfoFiles", "PrefixFileNamesWithModelName" })
            Set(settings, "Decompile" + part + "IsChecked", false);

        var worker = (BackgroundWorker)Activator.CreateInstance(asm.GetType("Crowbar.Decompiler", true));
        var finished = new ManualResetEvent(false);
        Exception error = null;
        object result = null;
        worker.ProgressChanged += (sender, e) => {
            if (e.UserState != null) Console.WriteLine(e.UserState.ToString());
        };
        worker.RunWorkerCompleted += (sender, e) => {
            error = e.Error;
            if (error == null && !e.Cancelled) result = e.Result;
            finished.Set();
        };
        worker.RunWorkerAsync();
        finished.WaitOne();
        if (error != null) throw error;
        if (result == null) throw new InvalidOperationException("Crowbar stopped early.");
        string status = result.GetType().GetField("theStatus", All).GetValue(result).ToString();
        Console.WriteLine("Crowbar status: " + status);
        return status == "Success" ? 0 : 2;
    }

    static int Main(string[] args)
    {
        Console.OutputEncoding = new UTF8Encoding(false);
        try { return Run(args); }
        catch (Exception e) {
            Console.Error.WriteLine("Crowbar could not decompile this model. " + e.GetBaseException().Message);
            Console.Error.WriteLine(e);
            return 1;
        }
    }
}
