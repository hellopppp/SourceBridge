using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Interop;
using System.Windows.Markup;
using System.Windows.Media;
using System.Windows.Shapes;
using Path = System.IO.Path;
using PickerDialog = Microsoft.Win32.OpenFileDialog;

[assembly: AssemblyProduct("Source Bridge")]
[assembly: AssemblyTitle("Source Bridge")]
[assembly: AssemblyVersion("0.0.1.0")]

internal class Desktop
{
    [STAThread]
    static void Main(string[] args)
    {
        try {
            var app = new Application();
            var window = new BridgeWindow(AppDomain.CurrentDomain.BaseDirectory, args);
            app.Run(window.View);
        }
        catch (Exception e) { MessageBox.Show(e.GetBaseException().Message, "Source Bridge"); }
    }
}

internal class BridgeWindow
{
    internal readonly Window View;
    readonly string home, engine, prefs;
    readonly Dictionary<string, TextBox> tools = new Dictionary<string, TextBox>();
    readonly List<string> clips = new List<string>();
    readonly List<string> messages = new List<string>();
    readonly List<string> warnings = new List<string>();
    readonly JavaScriptSerializer json = new JavaScriptSerializer {MaxJsonLength = 32*1024*1024};
    class ModelFile {
        public string Path, Member, Folder;
        public string Name { get { return System.IO.Path.GetFileName(Member ?? Path); } }
        public string Spec { get { return Member==null ? Path : Path + "::" + Member; } }
    }
    readonly List<ModelFile> models = new List<ModelFile>();
    List<ModelFile> editing;
    string source { get { return models.Count==0 ? null : models[0].Path; } }
    string member { get { return models.Count==0 ? null : models[0].Member; } }
    string result, outDir, request, failure, summary, selectionFolder;
    bool busy, closing, cancelled, setup;
    string[] choices = new string[0];
    TaskCompletionSource<string[]> choosing;
    readonly HashSet<string> picked = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
    bool filtering;
    int pct;
    const string SourceFilter = "Source models or Blender files|*.mdl;*.vpk;*.7z;*.zip;*.qc;*.qci;*.smd;*.dmx;*.blend|All files|*.*";
    const string ClipFilter = "Source animations|*.smd;*.dmx";
    const string EmptyClips = "Optional SMD or DMX files for the same rig.";
    static readonly Brush Yellow = ColorBrush("#F0C177"), Green = ColorBrush("#72E3C7"), Red = ColorBrush("#FF9898");

    static SolidColorBrush ColorBrush(string html)
    {
        return new SolidColorBrush((Color)ColorConverter.ConvertFromString(html));
    }

    internal T Find<T>(string name) where T:class
    {
        T value = View.FindName(name) as T;
        if (value == null) throw new InvalidOperationException("Missing control " + name);
        return value;
    }
    TextBlock Label(string id) { return Find<TextBlock>(id); }
    TextBox Input(string id) { return Find<TextBox>(id); }
    Button Btn(string id) { return Find<Button>(id); }
    bool On(string id) { return Find<CheckBox>(id).IsChecked == true; }
    void Display(string id, bool show) { Find<UIElement>(id).Visibility = show ? Visibility.Visible : Visibility.Collapsed; }
    void Click(string id, Action action) { Btn(id).Click += (s,e) => action(); }

    [DllImport("dwmapi.dll")]
    static extern int DwmSetWindowAttribute(IntPtr hwnd, int attribute, ref int value, int size);

    internal BridgeWindow(string directory, string[] args, bool testing = false)
    {
        home = directory;
        engine = Path.Combine(home, "SourceBridge", "bridge.py");
        prefs = testing ? null : Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                                               "SourceBridge", "preferences.json");
        using (Stream xaml = Assembly.GetExecutingAssembly().GetManifestResourceStream("SourceBridge.Main.xaml"))
            View = (Window)XamlReader.Load(xaml);
        View.MaxHeight = SystemParameters.WorkArea.Height;
        View.SourceInitialized += (s,e) => {
            int yes = 1;
            DwmSetWindowAttribute(new WindowInteropHelper(View).Handle, 20, ref yes, 4);
        };
        ToolRow("blender", "Blender", "Blender executable|blender.exe|Applications|*.exe");
        ToolRow("crowbar", "Crowbar 0.74", "Crowbar executable|Crowbar.exe|Applications|*.exe");
        ToolRow("source-tools", "Blender Source Tools", "Add-on archive|*.zip");
        ToolRow("vtflib", "VTFEdit  ·  64-bit VTFLib", "VTFLib library|VTFLib.dll");
        Defaults();
        Input("OutputFolder").Text = Path.Combine(home, "Blender Exports");
        LoadPrefs();
        UpdateTools();

        Click("BrowseSource", async () => await BrowseFiles(false));
        Click("AddFiles", async () => await BrowseFiles(true));
        Click("ManageFiles", () => {
            editing = new List<ModelFile>(models);
            Panel("Models in this scene","Manage","Apply","Cancel","The main model receives extra clips. Select multiple files with Ctrl or Shift.");
            ShowSelections();
        });
        Click("MakeMain", () => {
            int i=Find<ListBox>("ModelList").SelectedIndex;
            if (i<1) return;
            var model=editing[i];
            editing.RemoveAt(i);
            editing.Insert(0,model);
            ShowSelections();
        });
        Click("RemoveFiles", () => {
            var list=Find<ListBox>("ModelList");
            if (list.SelectedItems.Count==editing.Count) {
                Label("PanelNote").Text="Keep at least one model. Use Change files to replace the entire selection.";
                return;
            }
            var selected=list.SelectedItems.Cast<string>().Select(s=>editing[list.Items.IndexOf(s)]).ToArray();
            foreach(var model in selected) editing.Remove(model);
            ShowSelections();
        });
        Click("ChooseFolder", async () => {
            string dir = PickFolder(home, "Choose a directory containing Source models");
            if (dir != null) await SelectInput(dir);
        });
        Click("ChangeModel", async () => { await SelectInput(selectionFolder ?? source); });
        Click("AddClips", () => {
            var picker = new PickerDialog { Filter=ClipFilter, Multiselect=true, Title="Add skeletal animations" };
            if (source != null) picker.InitialDirectory = Path.GetDirectoryName(source);
            if (picker.ShowDialog(View) == true) AddClips(picker.FileNames);
        });
        Click("ClearClips", () => { clips.Clear(); UpdateClips(); ResetResult(); });
        Click("OutputBrowse", () => ChooseDirectory("OutputFolder","Choose where to save new conversions"));
        Click("ContentBrowse", () => ChooseDirectory("ContentFolder","Choose a mod, game or materials folder"));
        Click("ToolsButton", () => Panel("Tool locations", "ToolFields", "Save", "Auto-detect",
                                       "Tools run locally in separate processes."));
        Click("ClosePanel", () => HidePanel(false));
        Click("AcceptPanel", () => HidePanel(true));
        Click("SecondaryPanel", () => {
            if (Shown("ToolFields")) Defaults();
            else if (Shown("LogText")) {
                if (outDir != null) OpenPath(Path.Combine(outDir,"import.log"));
            } else HidePanel(false);
        });
        Click("DetailsButton", Details);
        Click("FolderButton", () => OpenPath(outDir));
        Click("ConvertButton", async () => {
            if (busy) { Stop(); return; }
            if (!String.IsNullOrEmpty(result)) { OpenResult(result); return; }
            if (IsBlend && clips.Count==0) { OpenResult(source); return; }
            await Convert();
        });
        Input("Filter").TextChanged += (s,e) => Filter();
        Find<ListBox>("Choices").SelectionChanged += (s,e) => {
            if (filtering) return;
            foreach(string name in e.RemovedItems) picked.Remove(name);
            foreach(string name in e.AddedItems) picked.Add(name);
            UpdatePicker();
        };
        Find<ListBox>("Choices").MouseDoubleClick += (s,e) => {
            if (Find<ListBox>("Choices").SelectedItem != null) HidePanel(true);
        };
        foreach (var name in new[] {"Animations", "Shared", "Textures", "Pack", "Extras"}) {
            Find<CheckBox>(name).Click += (s,e) => { Dependencies(); ResetResult(); };
        }
        Find<RadioButton>("Stick").Click += (s,e) => ResetResult();
        Find<RadioButton>("Octahedral").Click += (s,e) => ResetResult();
        foreach(string id in new[]{"Combine","Separate"})
            Find<RadioButton>(id).Click += (s,e) => ResetResult();
        foreach (string name in new[] {"OutputFolder", "ContentFolder", "ArmatureName"})
            Input(name).TextChanged += (s,e) => { if (!busy) ResetResult(); };
        Find<Border>("Rail").SizeChanged += (s,e) => Progress(pct);
        View.PreviewKeyDown += (s,e) => {
            if (Shown("Overlay")) {
                if (e.Key == Key.Escape || e.Key == Key.Enter) { HidePanel(e.Key == Key.Enter); e.Handled=true; }
                return;
            }
            if (busy) return;
            if (e.Key == Key.O && Keyboard.Modifiers == ModifierKeys.Control) {
                Btn("BrowseSource").RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
                e.Handled = true;
            }
        };
        View.PreviewDragOver += (s,e) => {
            bool allowed = !busy && !Shown("Overlay") && e.Data.GetDataPresent(DataFormats.FileDrop);
            Label("DropMessage").Text=CanAppend && (e.KeyStates & DragDropKeyStates.ShiftKey)!=0 ?
                "Add to this scene" : CanAppend ? "Drop to replace   ·   Shift to add" : "Drop files to import";
            Display("DropShade", allowed);
            e.Effects = allowed ? DragDropEffects.Copy : DragDropEffects.None;
            e.Handled=true;
        };
        View.PreviewDragLeave += (s,e) => Display("DropShade", false);
        View.PreviewDrop += async (s,e) => {
            Display("DropShade", false);
            if (busy || Shown("Overlay")) return;
            var files = e.Data.GetData(DataFormats.FileDrop) as string[];
            e.Handled=true;
            if (files != null) await HandleDrop(files,CanAppend && (e.KeyStates & DragDropKeyStates.ShiftKey)!=0);
        };
        View.Closing += (s,e) => {
            if (busy) {
                e.Cancel = true;
                if (MessageBox.Show(View,"Stop the conversion and close Source Bridge?","Conversion in progress",
                        MessageBoxButton.YesNo, MessageBoxImage.Question) == MessageBoxResult.Yes) {
                    closing = true;
                    Stop();
                }
            }
        };
        View.Loaded += async (s,e) => { if (args.Length > 0) await HandleDrop(args); };
        setup = true;
        Dependencies();
        ResetResult();
    }

    void ToolRow(string key, string title, string filter)
    {
        var fields = Find<StackPanel>("ToolFields");
        fields.Children.Add(new TextBlock {Text=title, FontWeight=FontWeights.SemiBold, Margin=new Thickness(0,6,0,7)});
        var dock = new DockPanel {Margin = new Thickness(0,0,0,12)};
        var box = new TextBox { Height=36, AllowDrop=false };
        tools.Add(key,box);
        var browse = new Button {Content="Browse", Width=85, Margin=new Thickness(10,0,0,0)};
        DockPanel.SetDock(browse, Dock.Right);
        browse.Click += (s,e) => {
            var picker = new PickerDialog {Title = "Choose " + title, Filter=filter,
                InitialDirectory = File.Exists(box.Text) ? Path.GetDirectoryName(box.Text) : home};
            if (picker.ShowDialog(View)==true) box.Text = picker.FileName;
        };
        dock.Children.Add(browse);
        dock.Children.Add(box);
        fields.Children.Add(dock);
    }

    static string BestFile(string folder, string mask)
    {
        if (!Directory.Exists(folder)) return "";
        return Directory.GetFiles(folder,mask).OrderByDescending(NumericOrder).FirstOrDefault() ?? "";
    }
    static string NumericOrder(string name)
    {
        return Regex.Replace(name, @"\d+", match => match.Value.PadLeft(8,'0'));
    }
    static string BlenderFolder(string exe)
    {
        return string.IsNullOrWhiteSpace(exe) ? "" : (Path.GetDirectoryName(exe) ?? "");
    }
    string Python()
    {
        string folder = BlenderFolder(tools["blender"].Text);
        if (Directory.Exists(folder)) {
            var python = Directory.GetDirectories(folder)
                .OrderByDescending(NumericOrder)
                .Select(dir => Path.Combine(dir,"python","bin","python.exe")).FirstOrDefault(File.Exists);
            if (python != null) return python;
        }
        foreach (string dir in (Environment.GetEnvironmentVariable("PATH") ?? "").Split(';')) {
            try {
                var path = Path.Combine(dir,"python.exe");
                if (!path.Contains("WindowsApps") && File.Exists(path)) return path;
            } catch (ArgumentException) {}
        }
        throw new FileNotFoundException("Python could not be found. Choose the full Blender installation in Tools.");
    }
    void Defaults()
    {
        string root = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles), "Blender Foundation");
        tools["blender"].Text = Directory.Exists(root) ?
            Directory.GetDirectories(root, "Blender *").OrderByDescending(NumericOrder)
                .Select(dir => Path.Combine(dir,"blender.exe")).FirstOrDefault(File.Exists) ?? "" : "";
        tools["crowbar"].Text = Path.Combine(home,"Crowbar.exe");
        tools["source-tools"].Text = BestFile(home,"blender_source_tools*.zip");
        tools["vtflib"].Text = Path.Combine(home,"vtfedit","x64","VTFLib.dll");
    }

    readonly Dictionary<string,string> savedTools = new Dictionary<string,string>();
    void UpdateTools()
    {
        foreach(var tool in tools) savedTools[tool.Key] = tool.Value.Text.Trim().Trim('"');
        bool ready = savedTools.Values.All(File.Exists) && File.Exists(engine);
        Find<Ellipse>("ToolDot").Fill = ready ? Green : Yellow;
        var name = File.Exists(savedTools["blender"]) ? Path.GetFileName(BlenderFolder(savedTools["blender"])) : "";
        Label("Version").Text = ready ? name : "Check tools";
        Label("Version").ToolTip = ready ? savedTools["blender"] : string.Join("\n", savedTools.Values.Where(p => !File.Exists(p)));
    }
    void LoadPrefs()
    {
        if (!File.Exists(prefs)) return;
        try {
            var values = json.Deserialize<Dictionary<string,string>>(File.ReadAllText(prefs));
            foreach (var pair in values) {
                if (tools.ContainsKey(pair.Key) && File.Exists(pair.Value)) tools[pair.Key].Text=pair.Value;
                if (pair.Key=="output") Input("OutputFolder").Text = pair.Value;
                if (pair.Key=="content" && Directory.Exists(pair.Value)) Input("ContentFolder").Text = pair.Value;
            }
        } catch (Exception) { /* A stale profile should not block startup. */ }
    }
    void SavePrefs()
    {
        if (prefs==null) return;
        try {
            Directory.CreateDirectory(Path.GetDirectoryName(prefs));
            var values = new Dictionary<string,string>(savedTools);
            values["output"]=Input("OutputFolder").Text;
            values["content"]=Input("ContentFolder").Text;
            File.WriteAllText(prefs,json.Serialize(values));
        } catch (Exception e) { messages.Add("Could not save preferences. " + e.Message); }
    }

    bool Shown(string id) { return Find<UIElement>(id).Visibility == Visibility.Visible; }

    void Panel(string title, string panel, string ok, string secondary, string note)
    {
        foreach (string name in new[] {"Picker","Manage","ToolFields","LogText"}) Display(name, panel==name);
        Label("PanelTitle").Text=title;
        Label("PanelNote").Text=note;
        Btn("AcceptPanel").Content=ok;
        Btn("AcceptPanel").IsEnabled=true;
        Btn("SecondaryPanel").Content=secondary;
        Display("SecondaryPanel", !String.IsNullOrEmpty(secondary));
        Find<DockPanel>("MainContent").IsEnabled=false;
        Display("Overlay",true);
        if (panel=="Picker") Input("Filter").Focus(); else Btn("AcceptPanel").Focus();
    }

    void HidePanel(bool accept)
    {
        if (accept && Shown("Picker") && picked.Count==0 && Find<ListBox>("Choices").Items.Count==0) return;
        Display("Overlay",false);
        Find<DockPanel>("MainContent").IsEnabled=true;
        if (Shown("ToolFields")) {
            if (accept) { UpdateTools(); SavePrefs(); ResetResult(); }
            foreach(var tool in savedTools) tools[tool.Key].Text=tool.Value;
        }
        if (Shown("Manage") && accept) UpdateModels(editing);
        if (choosing!=null) {
            var task = choosing;
            choosing=null;
            if (accept && picked.Count==0) picked.Add((string)Find<ListBox>("Choices").Items[0]);
            task.TrySetResult(accept ? choices.Where(s=>picked.Contains(s)).ToArray() : null);
        }
    }
    void UpdatePicker()
    {
        int count=Find<ListBox>("Choices").Items.Count;
        Label("PanelNote").Text=count+" of "+choices.Length+" files  ·  Ctrl or Shift selects multiple. Filter by name or path.";
        Btn("AcceptPanel").Content=picked.Count>0 ? "Use selected ("+picked.Count+")" : "Select";
        Btn("AcceptPanel").IsEnabled=count>0 || picked.Count>0;
    }
    void Filter()
    {
        string term = Input("Filter").Text.Trim();
        var shown = choices.Where(c => c.IndexOf(term, StringComparison.OrdinalIgnoreCase)>=0).ToList();
        var list = Find<ListBox>("Choices");
        filtering=true;
        list.ItemsSource = shown;
        foreach(var name in shown) if (picked.Contains(name)) list.SelectedItems.Add(name);
        filtering=false;
        UpdatePicker();
    }
    Task<string[]> Choose(string title, string[] options)
    {
        if (options.Length==0) throw new IOException("No Source models were found here.");
        if (options.Length==1) return Task.FromResult(options);
        choices=options;
        picked.Clear();
        choosing=new TaskCompletionSource<string[]>();
        Panel(title,"Picker","Select","Cancel","");
        Input("Filter").Text="";
        Filter();
        return choosing.Task;
    }

    void ShowSelections()
    {
        var list = Find<ListBox>("ModelList");
        list.ItemsSource=editing.Select((m,i)=>(i==0?"Main":"   "+(i+1).ToString())+"    "+m.Name+"     ·     "+m.Spec).ToArray();
        list.SelectedIndex=0;
    }
    async Task BrowseFiles(bool append)
    {
        var picker = new PickerDialog { Filter = SourceFilter, Multiselect=true, Title = append ?
            "Add models to this Blender scene" : "Choose one or more Source models or one Blender file",
            InitialDirectory = source == null ? home : Path.GetDirectoryName(source) };
        if (picker.ShowDialog(View) == true) await HandleDrop(picker.FileNames,append);
    }

    static string PickFolder(string start, string description)
    {
        using (var picker = new System.Windows.Forms.FolderBrowserDialog()) {
            picker.Description = description;
            picker.ShowNewFolderButton = true;
            if (Directory.Exists(start)) picker.SelectedPath=start;
            if (picker.ShowDialog() == System.Windows.Forms.DialogResult.OK) return picker.SelectedPath;
        }
        return null;
    }
    void ChooseDirectory(string id, string description)
    {
        TextBox box = Input(id);
        string dir=PickFolder(Directory.Exists(box.Text) ? box.Text : home,description);
        if (dir!=null) box.Text=dir;
    }
    void UpdateClips()
    {
        Display("ClearClips",clips.Count>0);
        Label("ClipsInfo").Text = clips.Count==0 ? (IsBlend ? "Add SMD or DMX clips to make an updated copy." : EmptyClips)
            : clips.Count==1 ? Path.GetFileName(clips[0]) : clips.Count+" clips  •  "+String.Join(", ",clips.Select(Path.GetFileName));
        Label("ClipsInfo").ToolTip = clips.Count==0 ? null : string.Join("\n",clips.Take(20));
    }
    void AddClips(IEnumerable<string> files)
    {
        foreach(string f in files)
            if (IsClip(f) && File.Exists(f) && !clips.Contains(f, StringComparer.OrdinalIgnoreCase)) clips.Add(f);
        UpdateClips();
        ResetResult();
    }
    static bool IsClip(string file)
    {
        return Regex.IsMatch(file,@"\.(smd|dmx)$",RegexOptions.IgnoreCase);
    }
    bool IsBlend { get { return source!=null && Path.GetExtension(source).ToLowerInvariant()==".blend"; } }
    bool CanAppend { get {return source!=null && !IsBlend;} }
    bool Separate { get {return Find<RadioButton>("Separate").IsChecked==true;} }

    static bool IsMotion(string file)
    {
        if (!IsClip(file)) return false;
        if (Path.GetExtension(file).Equals(".smd",StringComparison.OrdinalIgnoreCase)) {
            using(var reader=new StreamReader(file)) {
                string line;
                while ((line=reader.ReadLine())!=null)
                    if (line.Trim().Equals("triangles",StringComparison.OrdinalIgnoreCase)) return false;
            }
            return true;
        }
        using(var stream=File.OpenRead(file)) {
            var buf=new byte[Math.Min(stream.Length,4*1024*1024)];
            string text=Encoding.ASCII.GetString(buf,0,stream.Read(buf,0,buf.Length));
            return !text.Contains("DmeMesh") && (text.Contains("DmeAnimationList") || text.Contains("DmeChannelsClip"));
        }
    }

    void UpdateModels(List<ModelFile> selected)
    {
        if (selected.Count==0) return;
        if (source!=null && models[0].Spec!=selected[0].Spec) clips.Clear();
        models.Clear();
        models.AddRange(selected);
        selectionFolder=models[0].Folder;
        bool multi=models.Count>1;
        Label("SourceLabel").Text=multi?models[0].Name+"  +  "+(models.Count-1)+" more":models[0].Name;
        Label("SourceLabel").ToolTip=string.Join("\n",models.Take(30).Select(m=>m.Spec));
        Label("SourceDetail").Text=multi ? string.Join("   ·   ",models.Skip(1).Select(m=>m.Name)) :
            member==null ? Path.GetDirectoryName(source) : Path.GetFileName(source)+"  /  "+member;
        Label("SourceDetail").ToolTip=Label("SourceLabel").ToolTip;
        Display("ChangeModel",!multi && (member!=null || selectionFolder!=null));
        Display("ManageFiles",multi);
        Display("AssemblySettings",multi);
        Display("AddFiles",!IsBlend);
        Find<Viewbox>("DropIcon").Height=multi ? 36 : 55;
        Btn("BrowseSource").Content=multi?"Change files":"Change file";
        Display("ExistingSettings",IsBlend);
        Display("ModelSettings",!IsBlend);
        Find<StackPanel>("ContentControl").IsEnabled=!IsBlend;
        Label("SettingsTitle").Text=IsBlend?"Animation settings":"Import settings";
        Input("ArmatureName").Text="";
        UpdateClips();
        ResetResult();
    }

    internal async Task HandleDrop(string[] files, bool append=false)
    {
        if (files.Length==0) return;
        var list=append ? new List<ModelFile>(models) : new List<ModelFile>();
        var newClips=new List<string>();
        try {
            var paths=new List<string>();
            foreach(string file in files) {
                string path=Path.GetFullPath(file);
                if (Directory.Exists(path)) {
                    SetBusy(true);
                    Status("Searching folder",path,Green);
                    var options=await Task.Run(()=>ScanFolder(path));
                    SetBusy(false);
                    if (cancelled) { ResetResult(); return; }
                    var selected=await Choose("Choose one or more source files",options);
                    if (selected==null) { ResetResult(); return; }
                    paths.AddRange(selected.Select(s=>Path.Combine(path,s)));
                } else paths.Add(path);
            }
            foreach(string path in paths) {
                if (Regex.IsMatch(path,@"\.(vvd|vtx|ani|phy|vtf|vmt|vta)$",RegexOptions.IgnoreCase) && paths.Count>1) continue;
                if (!File.Exists(path) || !Regex.IsMatch(path,@"\.(mdl|qc|qci|vpk|7z|zip|smd|dmx|blend)$",RegexOptions.IgnoreCase))
                    throw new IOException("Choose a model, ZIP, 7Z, VPK, QC or Blender file.");
                if (Regex.IsMatch(path,@"\.(vpk|zip|7z)$",RegexOptions.IgnoreCase)) {
                    SetBusy(true);
                    Status("Reading archive",Path.GetFileName(path),Green);
                    var lines=new List<string>();
                    int exit=await Engine(new List<string>{path,"--list","--json-events"},s=>lines.Add(json.Deserialize<string>(s)));
                    SetBusy(false);
                    if (exit!=0) throw new IOException("Could not read this package. For split VPKs, choose the _dir.vpk file.");
                    if (cancelled) { ResetResult(); return; }
                    var selected=await Choose("Choose models in "+Path.GetFileName(path),lines.ToArray());
                    if (selected==null) { ResetResult(); return; }
                    foreach(var memberName in selected) list.Add(new ModelFile{Path=path,Member=memberName});
                }
                else if (IsClip(path) && await Task.Run(()=>IsMotion(path))) newClips.Add(path);
                else list.Add(new ModelFile{Path=path,Folder=files.Length==1 && Directory.Exists(files[0]) ? files[0] : null});
            }
            list=list.GroupBy(m=>m.Spec,StringComparer.OrdinalIgnoreCase).Select(g=>g.First()).ToList();
            if (list.Count>1 && list.Any(m=>m.Path.EndsWith(".blend",StringComparison.OrdinalIgnoreCase)))
                throw new IOException("Choose Source models to combine, or a single Blender scene to open or update.");
            if (list.Count==0 && (newClips.Count==0 || source==null))
                throw new IOException("Select a mesh or model first. Add animations with Add clips.");
            if (list.Count>0) UpdateModels(list);
            if (newClips.Count>0) AddClips(newClips);
        }
        catch(Exception e) {
            SetBusy(false);
            ResetResult();
            Status("Check the source files",e.GetBaseException().Message, Red);
        }
    }

    static string[] ScanFolder(string root)
    {
        var files = new List<string>();
        var loose = new List<string>();
        var stack=new Stack<string>();
        stack.Push(root);
        while (stack.Count>0) {
            string folder=stack.Pop();
            try {
                foreach(string entry in Directory.EnumerateFiles(folder)) {
                    string name=Path.GetFileName(entry);
                    if (Regex.IsMatch(name,@"\.(mdl|qc|vpk|7z|zip)$",RegexOptions.IgnoreCase)
                        && !Regex.IsMatch(name,@"^blender_source_tools|^vtfedit\.zip$|_\d{3}\.vpk$",RegexOptions.IgnoreCase)) files.Add(entry);
                    else if (IsClip(entry)) loose.Add(entry);
                }
                foreach(string dir in Directory.EnumerateDirectories(folder)) {
                    if ((File.GetAttributes(dir) & FileAttributes.ReparsePoint)!=0 ||
                        Regex.IsMatch(Path.GetFileName(dir),@"^(materials|Blender Exports|\.git|textures)$|_anims$",
                                      RegexOptions.IgnoreCase)) continue;
                    stack.Push(dir);
                }
            }
            catch(UnauthorizedAccessException) {}
            catch(IOException) {}
        }
        return (files.Count>0 ? files : loose).Select(f=>f.Substring(root.TrimEnd('\\').Length+1))
            .OrderBy(f=>f, StringComparer.OrdinalIgnoreCase).ToArray();
    }
    internal Task SelectInput(string path)
    {
        return HandleDrop(new[]{path});
    }
    void Dependencies()
    {
        Find<CheckBox>("Shared").IsEnabled=On("Animations");
        Find<CheckBox>("Pack").IsEnabled=On("Textures");
    }
    void ResetResult()
    {
        if (!setup || busy) return;
        result=outDir=failure=summary=null;
        messages.Clear(); warnings.Clear();
        Display("FolderButton",false);
        Display("DetailsButton",false);
        Progress(0);
        Label("ConvertLabel").Text=IsBlend?(clips.Count==0?"Open in Blender":"Save a copy"):"Create .blend";
        Label("ConvertIcon").Text=IsBlend && clips.Count==0?"\uE8A7":"\uE72A";
        Btn("ConvertButton").IsEnabled=source!=null;
        string detail = source==null ? "Select a model or a Blender file to start." :
            IsBlend ? (clips.Count==0 ? "Open with the Source sidebar, or add animation clips to save a copy." : "The original scene will stay unchanged.") :
            "A new folder will hold the Blender file and import report.";
        if (models.Count>1) {
            detail=Separate ? "Independent rigs will be placed side by side in one scene." :
                "Parts with matching bone positions and parents will share a rig.";
        }
        Status(source==null?"Ready to import":models.Count>1?models.Count+" models  ·  One .blend":Path.GetFileName(member ?? source),detail,null);
    }
    void Status(string title, string detail, Brush brush)
    {
        Label("StatusTitle").Text=title;
        Label("StatusTitle").Foreground=brush ?? View.Foreground;
        Label("Status").Text=detail;
        Label("Status").ToolTip=detail;
    }
    void Progress(int value)
    {
        pct=value;
        Find<Border>("Progress").Width=Math.Max(0,Find<Border>("Rail").ActualWidth*pct/100.0);
    }

    void SetBusy(bool value)
    {
        busy=value;
        Find<Grid>("Form").IsEnabled=!busy;
        Btn("ToolsButton").IsEnabled=!busy;
        Btn("ConvertButton").IsEnabled=true;
        if (busy) {
            cancelled=false;
            Label("ConvertLabel").Text="Stop";
            Label("ConvertIcon").Text="\uE71A";
        } else if (closing) View.Dispatcher.BeginInvoke(new Action(View.Close));
    }
    void Stop()
    {
        if (!busy || cancelled) return;
        cancelled=true;
        if (request!=null) File.WriteAllText(Path.ChangeExtension(request,".stop"),"stop");
        Btn("ConvertButton").IsEnabled=false;
        Label("ConvertLabel").Text="Stopping";
    }

    // JSON avoids the Windows command-line length limit for large clip lists.
    async Task<int> Engine(List<string> args, Action<string> onLine)
    {
        request=Path.Combine(Path.GetTempPath(),"sourcebridge-"+Guid.NewGuid().ToString("N")+".json");
        try {
            File.WriteAllText(request,json.Serialize(args),new UTF8Encoding(false));
            var start=new ProcessStartInfo(Python(),"-B -E -s -X utf8 -u \""+engine+"\" --request \""+request+"\"") {
                WorkingDirectory=home, UseShellExecute=false, CreateNoWindow=true,
                RedirectStandardOutput=true, RedirectStandardError=true,
                StandardOutputEncoding=Encoding.UTF8, StandardErrorEncoding=Encoding.UTF8
            };
            using (Process process=Process.Start(start)) {
                Task<string> errors=process.StandardError.ReadToEndAsync();
                string line;
                while ((line=await process.StandardOutput.ReadLineAsync())!=null) onLine(line);
                string text=await errors;
                await Task.Run((Action)process.WaitForExit);
                if (!String.IsNullOrWhiteSpace(text)) {
                    messages.Add(text.Trim());
                    if (process.ExitCode!=0 && failure==null)
                        throw new IOException(text.Trim().Split('\n').Last());
                }
                return process.ExitCode;
            }
        }
        finally {
            foreach(string f in new[] {request, Path.ChangeExtension(request,".stop")}) {
                try { File.Delete(f); } catch(IOException) {}
            }
            request=null;
        }
    }
    List<string> Arguments()
    {
        string output=Input("OutputFolder").Text.Trim().Trim('"');
        string content=Input("ContentFolder").Text.Trim().Trim('"');
        if (string.IsNullOrWhiteSpace(output)) throw new IOException("Choose an output folder first.");
        var args=new List<string>{source,"--json-events","--output",output};
        foreach (var tool in savedTools) {
            if (!String.IsNullOrEmpty(tool.Value)) args.AddRange(new[]{"--"+tool.Key,tool.Value});
        }
        if (member!=null) args.AddRange(new[]{"--model",member});
        foreach(var other in models.Skip(1)) args.AddRange(new[]{"--part",other.Spec});
        if (models.Count>1 && Separate) args.Add("--separate-rigs");
        if (!IsBlend) {
            if (content.Length>0) args.AddRange(new[]{"--content",content});
            if (!On("Animations")) args.Add("--no-animations");
            else if (On("Shared")) args.Add("--shared-animations");
            if (!On("Textures")) args.Add("--no-textures");
            if (!On("Pack")) args.Add("--no-pack");
            if (On("Extras")) args.Add("--keep-extras");
            if (Find<RadioButton>("Octahedral").IsChecked==true) args.AddRange(new[]{"--bones","OCTAHEDRAL"});
        }
        else if (!string.IsNullOrWhiteSpace(Input("ArmatureName").Text))
            args.AddRange(new[]{"--armature",Input("ArmatureName").Text.Trim()});
        foreach(string file in clips) args.AddRange(new[]{"--animation",file});
        return args;
    }
    void ProcessEvent(string line)
    {
        if (!line.StartsWith("{")) { messages.Add(line); return; }
        var entry=json.Deserialize<Dictionary<string,object>>(line);
        string kind=(string)entry["kind"], message=(string)entry["message"];
        switch(kind) {
            case "output":
                outDir=message;
                break;
            case "progress":
                int percent=(int)entry["percent"];
                Progress(percent);
                summary=message;
                Status("Converting  ·  " + percent + "%",message,Green);
                messages.Add(message);
                break;
            case "warning":
                warnings.Add(message);
                break;
            case "note":
                messages.Insert(0,message);
                break;
            case "error":
                failure=message;
                break;
            case "complete":
                result=message;
                break;
        }
    }

    internal async Task Convert()
    {
        ResetResult();
        SetBusy(true);
        Status("Starting conversion",source,Green);
        try {
            SavePrefs();
            int exit=await Engine(Arguments(),ProcessEvent);
            if ((exit!=0 || result==null) && failure==null)
                failure="Conversion stopped before Blender could verify the file. See details.";
        }
        catch (Exception e) { failure=e.GetBaseException().Message; }
        finally { SetBusy(false); }
        Display("DetailsButton",true);
        Display("FolderButton",Directory.Exists(outDir));
        if (cancelled || failure!=null) {
            Status(cancelled ? "Conversion stopped" : "Conversion failed",
                cancelled ? "Incomplete output is kept separately." : failure,cancelled?Yellow:Red);
            Label("ConvertLabel").Text="Try again";
            Label("ConvertIcon").Text="\uE72C";
            Progress(0);
        }
        else {
            Status(warnings.Count>0 ? "Saved with " + warnings.Count + (warnings.Count==1 ? " warning" : " warnings") : "Saved and verified",
                   summary,warnings.Count>0?Yellow:Green);
            Label("ConvertLabel").Text="Open in Blender";
            Label("ConvertIcon").Text="\uE8A7";
        }
    }
    void Details()
    {
        var text = new List<string>();
        if (failure!=null) text.Add(failure+"\n");
        if (result!=null) text.Add("Saved  " + result+"\n"+summary+"\n");
        if (warnings.Count>0) {
            text.Add("Warnings");
            text.AddRange(warnings);
            text.Add("");
        }
        text.AddRange(messages);
        Input("LogText").Text=string.Join(Environment.NewLine,text);
        Input("LogText").ScrollToHome();
        Panel("Conversion details","LogText","Close",outDir==null?"":"Open full log",
            outDir==null?"":"The output folder also contains report.json.");
    }
    void OpenPath(string path)
    {
        try {
            if (!Directory.Exists(path) && !File.Exists(path)) throw new FileNotFoundException("File no longer exists.");
            Process.Start(new ProcessStartInfo(path){ UseShellExecute=true });
        } catch(Exception ex) { MessageBox.Show(View,ex.Message,"Source Bridge"); }
    }
    void OpenResult(string file)
    {
        try {
            if (!File.Exists(file)) throw new FileNotFoundException("This file has been moved or removed.");
            string panel=Path.Combine(home,"SourceBridge","source_bridge_panel.py");
            string args="\""+file+"\"";
            if (File.Exists(panel)) args+=" --python \""+panel+"\"";
            Process.Start(new ProcessStartInfo(savedTools["blender"],args){UseShellExecute=false});
        } catch(Exception ex) { MessageBox.Show(View,ex.Message,"Source Bridge"); }
    }
}
