using System;
using System.IO;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;
using System.Windows.Media.Imaging;
using System.Windows.Threading;

internal static class DesktopChecks
{
    static int status;
    static void Click(BridgeWindow bridge,string name)
    {
        bridge.Find<Button>(name).RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
    }
    [STAThread] public static int Main(string[] args)
    {
        var app = new Application { ShutdownMode = ShutdownMode.OnExplicitShutdown };
        app.Dispatcher.BeginInvoke(new Action(async () => {
            try { await Check(args); }
            catch (Exception e) { Console.Error.WriteLine(e); status = 1; }
            app.Shutdown();
        }));
        app.Run();
        return status;
    }

    static void Render(BridgeWindow bridge, string path, int w=973, int h=711)
    {
        FrameworkElement root=(FrameworkElement)bridge.View.Content;
        root.Measure(new Size(w,h));
        root.Arrange(new Rect(0,0,w,h));
        root.UpdateLayout();
        var target=new RenderTargetBitmap(w,h,96,96,PixelFormats.Pbgra32);
        target.Render(root);
        var encoder=new PngBitmapEncoder();
        encoder.Frames.Add(BitmapFrame.Create(target));
        using (Stream file=File.Create(path)) encoder.Save(file);
    }

    static async Task Check(string[] args)
    {
        var bridge=new BridgeWindow(args[0],new string[0], true);
        string dir=args[1];
        Directory.CreateDirectory(dir);
        Render(bridge,Path.Combine(dir,"empty.png"));
        bridge.Find<Button>("ToolsButton").RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
        Render(bridge,Path.Combine(dir,"tools.png"));
        bridge.Find<Button>("ClosePanel").RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
        if (args.Length < 3) return;
        await bridge.SelectInput(args[2]);
        bridge.Find<TextBox>("OutputFolder").Text=dir;
        Render(bridge,Path.Combine(dir,"selected.png"));
        if (!bridge.Find<Button>("ConvertButton").IsEnabled) throw new Exception("Import is disabled.");
        await bridge.Convert();
        Render(bridge,Path.Combine(dir,"done.png"));
        Render(bridge,Path.Combine(dir,"compact.png"),830,600);
        Console.WriteLine(bridge.Find<TextBlock>("StatusTitle").Text);
        Console.WriteLine(bridge.Find<TextBlock>("Status").Text);
        bridge.Find<Button>("DetailsButton").RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
        Render(bridge,Path.Combine(dir,"details.png"));
        if (bridge.Find<TextBlock>("ConvertLabel").Text!="Open in Blender")
            throw new Exception(bridge.Find<TextBox>("LogText").Text);
        Click(bridge,"ClosePanel");
        await CheckAssembly(bridge,dir);
    }

    static async Task CheckAssembly(BridgeWindow bridge,string dir)
    {
        string folder=Directory.CreateDirectory(Path.Combine(dir,"loose")).FullName;
        string first=Path.Combine(folder,"body.smd"), second=Path.Combine(folder,"hat.smd");
        const string bones = "version 1\nnodes\n0 \"root\" -1\n1 \"tip\" 0\nend\nskeleton\ntime 0\n";
        const string pose = "0 0 0 0 0 0 0\n1 0 0 1 0 0 0\n";
        const string triangle = "end\ntriangles\nswatch\n0 -1 0 0 0 -1 0 0 0 1 0 1\n0 1 0 0 0 -1 0 1 0 1 0 1\n1 0 0 2 0 -1 0 .5 1 1 1 1\nend\n";
        File.WriteAllText(first,bones+pose+triangle);
        File.WriteAllText(second,bones+pose+triangle.Replace("1 0 0 2 0","1 0 0 3 0"));
        bridge.Find<CheckBox>("Textures").IsChecked=false;
        var pending=bridge.SelectInput(folder);
        for(int attempt=0;attempt<100 && !pending.IsCompleted && bridge.Find<StackPanel>("ToolFields").IsVisible==false;attempt++) {
            if (bridge.Find<Grid>("Overlay").Visibility==Visibility.Visible && bridge.Find<ListBox>("Choices").Items.Count==2) break;
            await Task.Delay(25);
        }
        if (bridge.Find<ListBox>("Choices").Items.Count!=2) throw new Exception("Missing folder choices");
        bridge.Find<ListBox>("Choices").SelectAll();
        Render(bridge,Path.Combine(dir,"picker.png"));
        Click(bridge,"AcceptPanel");
        await pending;
        if (bridge.Find<DockPanel>("AssemblySettings").Visibility!=Visibility.Visible) throw new Exception("Missing multi-model controls");
        Render(bridge,Path.Combine(dir,"multi.png"));
        Render(bridge,Path.Combine(dir,"multi-small.png"),830,600);
        Click(bridge,"ManageFiles");
        bridge.Find<ListBox>("ModelList").SelectedIndex=1;
        Click(bridge,"MakeMain");
        Render(bridge,Path.Combine(dir,"arrange.png"));
        Click(bridge,"AcceptPanel");
        if (!bridge.Find<TextBlock>("SourceLabel").Text.StartsWith("hat.smd")) throw new Exception("Failed to change main model");
        await bridge.Convert();
        string summary=bridge.Find<TextBlock>("Status").Text;
        if (!summary.Contains("2 bones") || !summary.Contains("2 meshes")) throw new Exception("Shared bones: "+summary);
        Console.WriteLine("Combined • "+summary);
        Click(bridge,"ManageFiles");
        bridge.Find<ListBox>("ModelList").SelectedIndex=1;
        Click(bridge,"RemoveFiles");
        Click(bridge,"AcceptPanel");
        if (bridge.Find<DockPanel>("AssemblySettings").Visibility==Visibility.Visible) throw new Exception("Failed to remove model");
        await bridge.HandleDrop(new[]{first},true);
        bridge.Find<RadioButton>("Separate").IsChecked=true;
        await bridge.Convert();
        summary=bridge.Find<TextBlock>("Status").Text;
        if (!summary.Contains("4 bones") || !summary.Contains("2 meshes")) throw new Exception("Separate rigs: "+summary);
        Console.WriteLine("Separate • "+summary);
    }
}
