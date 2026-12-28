using System;
using System.IO;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Runtime.InteropServices;
using System.Windows.Forms;
using System.Diagnostics;

// Non-activating guide only. No screen capture, app control, or text input.
sealed class Guide:Form {
    [DllImport("user32.dll")] static extern bool SetProcessDPIAware();
    [DllImport("dwmapi.dll")] static extern int DwmFlush();
    [DllImport("user32.dll")] static extern short GetAsyncKeyState(int key);
    readonly string folder;
    readonly Timer timer=new Timer();
    readonly Color blue=Color.FromArgb(27,121,255);
    string id="",phase="ready";
    float px=-100,py=-100,scale=1;
    int age;
    static readonly string[][] steps={
        new[]{"tray","核对窗口","已找到正在运行的微信","临时显示，保留当前会话"},
        new[]{"view","本机读取","仅识别当前会话内容","读完恢复原窗口状态"},
        new[]{"back","恢复窗口","已结束读图","核对位置和前台窗口"},
        new[]{"ready","正在准备","已收到微信通知","核对当前会话"}
    };
    protected override bool ShowWithoutActivation {get{return true;}}
    protected override CreateParams CreateParams {get{var p=base.CreateParams;p.ExStyle|=0x080800A0;return p;}}
    Guide(string root){
        folder=root;Text="80 · DeepSeek Harness"; FormBorderStyle=FormBorderStyle.None;
        ShowInTaskbar=false;TopMost=true;DoubleBuffered=true;StartPosition=FormStartPosition.Manual;
        BackColor=Color.Magenta;TransparencyKey=Color.Magenta;Bounds=Screen.PrimaryScreen.WorkingArea;
        timer.Tick+=Tick;timer.Interval=30;timer.Start();
    }
    void Ack(string name,string value){
        string tmp=Path.Combine(folder,name+".writing");
        File.WriteAllText(tmp,value);
        File.Move(tmp,Path.Combine(folder,name+".ack"));
    }
    void Tick(object sender,EventArgs a){
        try {
            if(!Directory.Exists(folder) || ++age>4500 || File.Exists(Path.Combine(folder,"stop"))){Close();return;}
            if((GetAsyncKeyState(27)&0x8000)!=0){File.WriteAllText(Path.Combine(folder,"stop"),"user");Close();return;}
            string p=Path.Combine(folder,"guide.cmd.txt");
            if(!File.Exists(p))return;
            string[] args;
            try {
                using(var f=new FileStream(p,FileMode.Open,FileAccess.Read,FileShare.ReadWrite|FileShare.Delete))
                using(var rd=new StreamReader(f))args=rd.ReadToEnd().Split(' ');
            }catch(IOException){return;}
             catch(UnauthorizedAccessException){return;}
            if(args.Length!=8||args[0]==id||!System.Text.RegularExpressions.Regex.IsMatch(args[0],"^[a-f0-9]{12}$"))return;
            id=args[0];age=0;
            if(args[1]=="off"){Close();return;}
            if(args[1]=="hide"){
                Hide();
                bool hidden=!Visible && DwmFlush()==0;
                Ack(id,hidden?"hidden":"failed");return;
            }
            phase=args[1];
            int l=int.Parse(args[2]),t=int.Parse(args[3]),w=int.Parse(args[4]),h=int.Parse(args[5]);
            px=int.Parse(args[6]);py=int.Parse(args[7]);
            Rectangle display=Screen.PrimaryScreen.Bounds;
            if(l==0 && t==0 && w>0 && h>0 && Math.Abs((double)w/h-(double)display.Width/display.Height)<.005){
                Bounds=display;px*=display.Width/(float)w;py*=display.Height/(float)h;
            }else if(w>=500 && h>=330 && w<15000 && h<10000)Bounds=new Rectangle(l,t,w,h);
            if(!Visible)Show();
            Refresh();DwmFlush();Ack(id,Visible?"shown":"failed");
        }catch(Exception ex){
            try{File.WriteAllText(Path.Combine(folder,"stop"),ex.GetType().Name);}catch{}
            Close();
        }
    }
    static GraphicsPath Round(RectangleF r,float a) {
        GraphicsPath p=new GraphicsPath();float d=a*2;
        p.AddArc(r.X,r.Y,d,d,180,90);p.AddArc(r.Right-d,r.Y,d,d,270,90);
        p.AddArc(r.Right-d,r.Bottom-d,d,d,0,90);p.AddArc(r.X,r.Bottom-d,d,d,90,90);
        p.CloseFigure();return p;
    }
    static void Label(Graphics g,string text,int x,int y,int sz,Color color,bool bold=false){
        using(var font=new Font("Microsoft YaHei UI",sz,bold?FontStyle.Bold:FontStyle.Regular,GraphicsUnit.Pixel))
        using(var brush=new SolidBrush(color)) g.DrawString(text,font,brush,x,y);
    }
    protected override void OnPaint(PaintEventArgs e) {
        base.OnPaint(e);
        Graphics g=e.Graphics;
        g.SmoothingMode=SmoothingMode.AntiAlias;
        g.TextRenderingHint=System.Drawing.Text.TextRenderingHint.AntiAliasGridFit;
        scale=Math.Max(.9f,Math.Min(1.6f,Width/1600f));
        using(var pen=new Pen(blue,5*scale))g.DrawRectangle(pen,2,2,Width-5,Height-5);
        var row=Array.Find(steps,s=>s[0]==phase)??steps[0];
        float x=px>Width-420*scale?20:Width-366*scale,y=Math.Min(Height-200*scale,90*scale);
        g.TranslateTransform(x,y);g.ScaleTransform(scale,scale);
        using(var shape=Round(new RectangleF(0,0,344,173),15))
        using(var bg=new SolidBrush(Color.FromArgb(15,30,56)))
        using(var line=new Pen(blue,2)){g.FillPath(bg,shape);g.DrawPath(line,shape);}
        Label(g,"DeepSeek Harness",18,14,17,Color.White,true);
        Label(g,row[1],246,16,14,Color.FromArgb(125,206,255),true);
        using(var pen=new Pen(Color.FromArgb(54,76,108)))g.DrawLine(pen,19,47,324,47);
        Label(g,"状态",18,59,14,Color.LightSteelBlue); Label(g,row[2],68,57,15,Color.White);
        Label(g,"下一步",18,92,14,Color.LightSteelBlue);Label(g,row[3],68,90,15,Color.White,true);
        Label(g,"80 号  /  微信播报                  按 Esc 停止",18,134,13,Color.LightSteelBlue);
        g.ResetTransform();
        if(px<0||py<0||px>=Width||py>=Height)return;
        g.TranslateTransform(px,py);g.ScaleTransform(scale,scale);
        using(var pen=new Pen(blue,4))g.DrawEllipse(pen,-23,-23,46,46);
        Point[] points={new Point(0,0),new Point(6,46),new Point(16,34),new Point(27,55),
                        new Point(37,49),new Point(25,29),new Point(43,26)};
        using(var brush=new SolidBrush(blue))
        using(var pen=new Pen(Color.White,3)){g.FillPolygon(brush,points);g.DrawPolygon(pen,points);}
    }
    [STAThread] static void Main(string[] a){
        if(a.Length!=1||!Directory.Exists(a[0]))return;
        SetProcessDPIAware();Application.EnableVisualStyles();
        using(var w=new Guide(a[0])){Application.Run();}
    }
    protected override void OnFormClosed(FormClosedEventArgs e){timer.Stop();base.OnFormClosed(e);Application.ExitThread();}
}
