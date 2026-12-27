package top.xinmatrix.secretarylab;

import android.app.PendingIntent;
import android.content.*;
import android.content.pm.*;
import android.net.Uri;
import android.os.*;
import android.provider.Settings;
import android.view.View;
import android.view.Gravity;
import android.graphics.*;
import android.graphics.drawable.GradientDrawable;
import android.content.res.ColorStateList;
import android.widget.*;
import java.io.*;
import java.lang.ref.WeakReference;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.Locale;
import java.util.concurrent.*;
import javax.net.ssl.SSLSocket;
import org.json.JSONObject;

/** Only the paired PC may supply bytes. A QR never supplies a download location. */
public final class Updater extends LocalPage {
    private static final ExecutorService IO=Executors.newSingleThreadExecutor();
    private static WeakReference<Updater> current=new WeakReference<>(null);
    private static Intent approval;
    private static volatile int pending=-1;
    private static final long LIMIT=128L*1024*1024;
    private TextView status,headline,percent;
    private ImageView stateIcon;
    private static final int VIEW_INSTALL=401;
    private Button action,alternate;
    private boolean useSession;
    private boolean preparing;
    private ProgressBar bar;
    private volatile boolean visible;
    private boolean settings;
    private volatile boolean closed;
    private volatile SSLSocket active;
    private JSONObject offer;

    @Override protected void onCreate(Bundle state) {
        super.onCreate(state);
        label(column,"应用更新",27);
        String installed="—";
        try {installed=getPackageManager().getPackageInfo(getPackageName(),0).versionName;}
        catch(PackageManager.NameNotFoundException ignored){}
        LinearLayout hero=card("","");
        hero.setPadding(dp(14),dp(16),dp(14),dp(21));
        hero.setGravity(Gravity.CENTER_HORIZONTAL);
        GradientDrawable sky=new GradientDrawable(GradientDrawable.Orientation.TL_BR,
            new int[]{0xff343054,0xff25213f,0xff1d1c2c});
        sky.setCornerRadius(dp(24));
        sky.setStroke(dp(1),0x26c4b6ff);
        hero.setBackground(sky);
        FrameLayout mark=new FrameLayout(this);
        hero.addView(mark,-1,dp(112));
        mark.addView(new View(this) {
            @Override protected void onDraw(Canvas canvas) {
                float x=getWidth()/2f,y=getHeight()/2f;
                Paint paint=new Paint(Paint.ANTI_ALIAS_FLAG);
                paint.setShader(new RadialGradient(x,y,dp(56),0xcc8f75ff,0x008f75ff,Shader.TileMode.CLAMP));
                canvas.drawRect(0,0,getWidth(),getHeight(),paint);
                paint.setShader(null);
                paint.setStyle(Paint.Style.STROKE);
                paint.setStrokeWidth(dp(1));
                paint.setColor(0x45c4b6ff);
                canvas.rotate(-12,x,y);
                canvas.drawOval(x-dp(102),y-dp(30),x+dp(102),y+dp(30),paint);
                paint.setStyle(Paint.Style.FILL);
                paint.setColor(0xffc4b6ff);
                canvas.drawCircle(x-dp(91),y+dp(14),dp(3),paint);
                canvas.drawCircle(x+dp(75),y-dp(20),dp(2),paint);
                paint.setColor(0xff82f0d4);
                canvas.drawCircle(x+dp(102),y,dp(3),paint);
            }
        },-1,-1);
        ImageView logo=new ImageView(this);
        logo.setImageDrawable(getApplicationInfo().loadIcon(getPackageManager()));
        mark.addView(logo,new FrameLayout.LayoutParams(dp(78),dp(78),Gravity.CENTER));
        TextView version=label(hero,installed,32);
        version.setGravity(Gravity.CENTER);
        version.setPadding(0,0,0,0);
        TextView caption=label(hero,"个人AI秘书  ·  当前版本",14);
        caption.setGravity(Gravity.CENTER);
        caption.setTextColor(Color.parseColor(ACCENT));
        LinearLayout box=card("","");
        box.setPadding(dp(20),dp(18),dp(20),dp(19));
        LinearLayout heading=new LinearLayout(this);
        heading.setGravity(Gravity.CENTER_VERTICAL);
        box.addView(heading,-1,-2);
        stateIcon=new ImageView(this);
        stateIcon.setScaleType(ImageView.ScaleType.FIT_XY);
        heading.addView(stateIcon,dp(26),dp(26));
        headline=label(heading,"",19);
        headline.setPadding(dp(11),0,0,0);
        headline.setLayoutParams(new LinearLayout.LayoutParams(0,-2,1));
        headline.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        percent=label(heading,"",16);
        percent.setTextColor(Color.parseColor(ACCENT));
        percent.setLayoutParams(new LinearLayout.LayoutParams(-2,-2));
        status=label(box,"",14);
        status.setPadding(0,dp(11),0,dp(10));
        status.setLineSpacing(dp(4),1);
        bar=new ProgressBar(this,null,android.R.attr.progressBarStyleHorizontal);
        bar.setProgressTintList(ColorStateList.valueOf(Color.parseColor(ACCENT)));
        bar.setIndeterminateTintList(ColorStateList.valueOf(Color.parseColor(ACCENT)));
        bar.setProgressBackgroundTintList(ColorStateList.valueOf(0xff424051));
        bar.setMax(100);
        box.addView(bar,-1,dp(20));
        action=button(box,"",null);
        tint(action,ACCENT,DARK);
        action.setTypeface(Typeface.DEFAULT_BOLD);
        alternate=button(box,"使用另一种安装方式",v->request(true));
        TextView note=label(column,"更新会保留配对和本机聊天记录",13);
        note.setGravity(Gravity.CENTER);
        note.setPadding(0,dp(18),0,0);
        if(pending>=0) installing();
        else {
            String manifest=getIntent().getStringExtra("updateManifest");
            if(manifest!=null && !manifest.isEmpty()) {
                try {
                    JSONObject item=new JSONObject(manifest);
                    if(newer(this,item)) {
                        offer=item;
                        showOffer();
                        return;
                    }
                } catch(org.json.JSONException ignored) { }
            }
            check();
        }
    }

    @Override protected void onResume() {
        super.onResume();
        visible=true;
        current=new WeakReference<>(this);
        if(approval!=null) {
            Intent next=approval;
            approval=null;
            confirmSession(next);
        } else if(pending>=0) {
            installing();
        } else if(settings) {
            settings=false;
            if(getPackageManager().canRequestPackageInstalls()) prepare(useSession);
            else showOffer();
        }
    }

    @Override protected void onPause() {visible=false;super.onPause();}
    @Override protected void onDestroy() {
        closed=true;
        SSLSocket socket=active;
        if(socket!=null) new Thread(()->{try{socket.close();}catch(Exception ignored){}}).start();
        super.onDestroy();
    }

    private void ui(Runnable r) {
        runOnUiThread(()->{if(!closed && !isFinishing()) r.run();});
    }

    static long code(PackageInfo p) {
        return Build.VERSION.SDK_INT>=28?p.getLongVersionCode():p.versionCode;
    }

    static Intent intent(Context context,String manifest) {
        return new Intent(context,Updater.class).putExtra("updateManifest",manifest);
    }

    static boolean newer(Context c,JSONObject item) {
        try {
            return item!=null && c.getPackageName().equals(item.getString("package"))
                && item.getString("name").matches("[0-9]+(\\.[0-9]+){1,3}")
                && item.getString("sha256").matches("[0-9a-f]{64}")
                && item.getLong("size")>0 && item.getLong("size")<=LIMIT
                && item.getLong("code")>code(c.getPackageManager().getPackageInfo(c.getPackageName(),0));
        } catch(Exception e) {return false;}
    }

    private static BufferedReader reader(SSLSocket socket) throws Exception {
        return new BufferedReader(new InputStreamReader(socket.getInputStream(),StandardCharsets.UTF_8));
    }

    private void state(String symbol,String color,String title,String message) {
        stateIcon.setImageDrawable(icon(symbol,color));
        headline.setText(title);
        status.setText(message);
        status.setVisibility(message.isEmpty()?View.GONE:View.VISIBLE);
        percent.setVisibility(View.GONE);
        bar.setVisibility(View.GONE);
        action.setVisibility(View.GONE);
        alternate.setVisibility(View.GONE);
    }

    private void primary(String title,View.OnClickListener click) {
        action.setText(title);
        action.setOnClickListener(click);
        action.setVisibility(View.VISIBLE);
    }

    private void busy(String icon,String title,String hint) {
        state(icon,ACCENT,title,hint);
        bar.setIndeterminate(true);
        bar.setVisibility(View.VISIBLE);
    }

    private void latest() {
        state("shield","#79E1AF","已是最新版本","已与配对电脑核对版本。");
        primary("检查更新",v->check());
    }

    private void installing() {
        state("download",ACCENT,"等待安装确认","请在系统安装页确认更新。");
    }

    private void verifying() {
        busy("shield","正在校验安装包","检查文件完整性和应用签名。");
    }

    private static String size(long bytes) {
        return String.format(Locale.ROOT,"%.1f MB",bytes/1e6);
    }

    private void progress(long bytes,long total) {
        int value=(int)(100*bytes/total);
        if(bar.getVisibility()!=View.VISIBLE || bar.isIndeterminate()) {
            state("download",ACCENT,"正在下载 "+offer.optString("name")," ");
            bar.setIndeterminate(false);
            bar.setVisibility(View.VISIBLE);
            percent.setVisibility(View.VISIBLE);
        }
        status.setText(size(bytes)+"  /  "+size(total));
        percent.setText(value+"%");
        bar.setProgress(value);
    }

    private void check() {
        offer=null;
        busy("retry","正在检查更新","正在向配对电脑获取版本信息…");
        IO.execute(()->{
            try(SSLSocket s=Peer.connect(this,unused->{})) {
                active=s;
                String result=Peer.authenticate(reader(s),s.getOutputStream(),"status/1");
                JSONObject item=new JSONObject(result).optJSONObject("update");
                PackageInfo installed=getPackageManager().getPackageInfo(getPackageName(),0);
                ui(()->{
                    if(item==null) failed("电脑已连接，暂时没有可用的安装包。");
                    else if(newer(this,item)) {offer=item;showOffer();}
                    else if(getPackageName().equals(item.optString("package")) && item.optLong("code")>0
                            && item.optLong("code")<=code(installed))
                        latest();
                    else failed("安装包信息不匹配，请检查电脑上的版本。");
                });
            } catch(Exception e) {ui(()->failed("联系不上电脑，请检查连接后再试。"));}
            finally {active=null;}
        });
    }

    private void failed(String text) {
        state("retry","#FFABAC","更新未完成",text);
        primary("重新检查",v->check());
    }

    private void showOffer() {
        if(offer==null) {check();return;}
        if(UpdateFile.cached(this,offer.optString("sha256")).isFile()) {
            retry("无需重新下载。");
            return;
        }
        state("download",ACCENT,"发现新版本 "+offer.optString("name"),
            size(offer.optLong("size"))+"  ·  使用当前网络下载。首次安装可能需要系统授权。");
        primary("下载并更新",v->request(false));
    }

    private void request(boolean session) {
        if(preparing || pending>=0 || offer==null || !visible) return;
        if(Mic.active) {status.setText("请先停止聆听，再更新应用。");return;}
        useSession=session;
        if(getPackageManager().canRequestPackageInstalls()) {prepare(session);return;}
        settings=true;
        try {startActivity(new Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
                                     Uri.parse("package:"+getPackageName())));}
        catch(Exception e) {settings=false;failed("请在系统设置里允许本应用安装更新。");}
    }

    private void retry(String reason) {
        preparing=false;
        bar.setVisibility(View.GONE);
        if(offer==null) {failed(reason);return;}
        if(!newer(this,offer)) {latest();return;}
        if(!UpdateFile.cached(this,offer.optString("sha256")).isFile()) {
            failed(reason+" 缓存已清理，请重新检查。");return;
        }
        state("download",ACCENT,"继续安装 "+offer.optString("name"),reason+" 安装包已保留。");
        primary("打开系统安装页",v->request(false));
        alternate.setVisibility(View.VISIBLE);
    }

    private void prepare(boolean session) {
        if(preparing || !visible || offer==null || !Assistant.unlocked(this) || Mic.active) return;
        preparing=true;
        action.setVisibility(View.GONE);
        alternate.setVisibility(View.GONE);
        JSONObject selected=offer;
        File target=UpdateFile.cached(this,selected.optString("sha256"));
        boolean reuse=target.isFile();
        if(reuse) verifying();
        else progress(0,selected.optLong("size"));
        IO.execute(()->{
            File temp=null;
            try {
                if(reuse) {
                    try {
                        verifyHash(target,selected);
                        verify(this,target,selected);
                    } catch(Exception invalid) {
                        target.delete();
                        throw new SecurityException();
                    }
                } else {
                    temp=File.createTempFile("download-",".apk",getCacheDir());
                    fetch(temp,selected);
                    ui(this::verifying);
                    verify(this,temp,selected);
                    if(!temp.renameTo(target)) throw new IOException();
                    File[] old=getCacheDir().listFiles((dir,name)->name.matches("update-[0-9a-f]{64}\\.apk"));
                    if(old!=null) for(File file:old) if(!file.equals(target)) file.delete();
                }
                if(session) {
                    try {install(target);}
                    catch(Exception e) {ui(()->retry("系统安装请求未完成，请尝试打开系统安装页。"));}
                } else ui(()->openInstaller(target));
            } catch(SecurityException e) {
                ui(()->{preparing=false;failed("安装包校验未通过，请重新检查。");});
            } catch(Exception e) {
                ui(()->{preparing=false;failed("下载未完成，请检查电脑连接和手机可用空间。");});
            } finally {
                active=null;
                if(temp!=null) temp.delete();
            }
        });
    }

    private void openInstaller(File file) {
        preparing=false;
        bar.setVisibility(View.GONE);
        if(!visible || !Assistant.unlocked(this) || Mic.active) {
            retry("请回到应用后继续安装。");return;
        }
        // Start from the visible activity. Only the system installer may read this APK.
        Intent intent=new Intent(Intent.ACTION_VIEW)
            .setDataAndType(UpdateFile.uri(this,file),UpdateFile.MIME)
            .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
        try {
            ResolveInfo target=getPackageManager().resolveActivity(intent,
                PackageManager.MATCH_DEFAULT_ONLY|PackageManager.MATCH_SYSTEM_ONLY);
            if(target==null || target.activityInfo==null || !target.activityInfo.exported
                || (target.activityInfo.applicationInfo.flags&ApplicationInfo.FLAG_SYSTEM)==0
                || "android".equals(target.activityInfo.packageName)) {
                retry("没有找到可直接打开的系统安装页，请使用另一种安装方式。");return;
            }
            intent.setClassName(target.activityInfo.packageName,target.activityInfo.name);
            installing();
            startActivityForResult(intent,VIEW_INSTALL);
        } catch(Exception e) {retry("系统安装页未能打开，请使用另一种安装方式。");}
    }

    @Override protected void onActivityResult(int request,int result,Intent data) {
        super.onActivityResult(request,result,data);
        if(request==VIEW_INSTALL && !closed) {
            // ACTION_VIEW does not reliably indicate why the activity returned.
            retry("尚未检测到新版本。若没有出现安装确认，请试另一种安装方式。");
        }
    }

    private static void verifyHash(File file,JSONObject item) throws Exception {
        if(file.length()!=item.getLong("size")) throw new SecurityException();
        MessageDigest hash=MessageDigest.getInstance("SHA-256");
        try(InputStream input=new FileInputStream(file)) {
            byte[] buf=new byte[65536];
            int n;
            while((n=input.read(buf))>0) hash.update(buf,0,n);
        }
        checkDigest(hash,item);
    }

    private void fetch(File file,JSONObject item) throws Exception {
        long total=item.getLong("size"), received=0;
        MessageDigest hash=MessageDigest.getInstance("SHA-256");
        try(SSLSocket s=Peer.connect(this,unused->{}); FileOutputStream output=new FileOutputStream(file)) {
            active=s;
            s.setSoTimeout(20000);
            OutputStream out=s.getOutputStream();
            if(!"READY update/1".equals(Peer.authenticate(reader(s),out,"update/1"))) throw new IOException();
            // The server waits for this exact digest before switching to binary.
            out.write((item.getString("sha256")+"\n").getBytes(StandardCharsets.US_ASCII));
            out.flush();
            InputStream in=s.getInputStream();
            byte[] buffer=new byte[65536];
            int shown=-1;
            while(received<total) {
                if(closed) throw new InterruptedIOException();
                int n=in.read(buffer,0,(int)Math.min(buffer.length,total-received));
                if(n<=0) throw new EOFException();
                output.write(buffer,0,n);
                hash.update(buffer,0,n);
                received+=n;
                int percent=(int)(100*received/total);
                if(shown!=percent) {
                    shown=percent;
                    long transferred=received;
                    ui(()->progress(transferred,total));
                }
            }
        }
        checkDigest(hash,item);
    }

    private static void checkDigest(MessageDigest hash,JSONObject item) throws Exception {
        StringBuilder digest=new StringBuilder();
        for(byte b:hash.digest()) digest.append(String.format(Locale.ROOT,"%02x",b&255));
        if(!digest.toString().equals(item.getString("sha256"))) throw new SecurityException();
    }

    private static Signature[] signers(PackageInfo info) {
        if(Build.VERSION.SDK_INT>=28) return info.signingInfo==null?null:info.signingInfo.getApkContentsSigners();
        return info.signatures;
    }

    static void verify(Context c,File file,JSONObject item) throws Exception {
        PackageManager pm=c.getPackageManager();
        int flags=Build.VERSION.SDK_INT>=28?PackageManager.GET_SIGNING_CERTIFICATES:PackageManager.GET_SIGNATURES;
        PackageInfo self=pm.getPackageInfo(c.getPackageName(),flags);
        PackageInfo next=pm.getPackageArchiveInfo(file.getAbsolutePath(),flags);
        if(next==null || !newer(c,item) || !self.packageName.equals(next.packageName)
            || code(next)!=item.getLong("code") || !item.getString("name").equals(next.versionName)
            || file.length()!=item.getLong("size")) throw new SecurityException();
        Signature[] a=signers(self),b=signers(next);
        if(a==null || b==null || a.length!=1 || b.length!=1 || !a[0].equals(b[0])) throw new SecurityException();
    }

    private void install(File file) throws Exception {
        PackageInstaller installer=getPackageManager().getPackageInstaller();
        PackageInstaller.SessionParams params=new PackageInstaller.SessionParams(PackageInstaller.SessionParams.MODE_FULL_INSTALL);
        params.setAppPackageName(getPackageName());
        params.setSize(file.length());
        if(Build.VERSION.SDK_INT>=31) params.setRequireUserAction(PackageInstaller.SessionParams.USER_ACTION_REQUIRED);
        int id=installer.createSession(params);
        boolean committed=false;
        try(PackageInstaller.Session session=installer.openSession(id)) {
            try(InputStream in=new FileInputStream(file); OutputStream out=session.openWrite("base.apk",0,file.length())) {
                byte[] buf=new byte[65536];
                int n;
                while((n=in.read(buf))>0) out.write(buf,0,n);
                session.fsync(out);
            }
            if(closed || !visible || !Assistant.unlocked(this) || Mic.active) throw new InterruptedIOException();
            Intent intent=new Intent(this,Result.class).setAction(getPackageName()+".INSTALL_RESULT");
            int flags=PendingIntent.FLAG_UPDATE_CURRENT;
            if(Build.VERSION.SDK_INT>=31) flags|=PendingIntent.FLAG_MUTABLE;
            PendingIntent callback=PendingIntent.getBroadcast(this,id,intent,flags);
            pending=id;
            session.commit(callback.getIntentSender());
            committed=true;
        } finally {
            if(!committed) {pending=-1;installer.abandonSession(id);}
        }
    }

    private void confirmSession(Intent next) {
        try {
            installing();
            startActivity(next);
        } catch(Exception e) {
            int id=pending;
            pending=-1;
            try {getPackageManager().getPackageInstaller().abandonSession(id);}
            catch(Exception ignored) {}
            retry("系统没有打开安装确认页。");
        }
    }

    static String reason(int status,Intent data) {
        String detail=data.getStringExtra(PackageInstaller.EXTRA_STATUS_MESSAGE);
        String code="";
        if(detail!=null) {
            java.util.regex.Matcher m=java.util.regex.Pattern.compile(
                "\\bINSTALL_(?:FAILED|PARSE_FAILED)_[A-Z0-9_]{1,64}\\b").matcher(detail);
            if(m.find()) code=" · "+m.group();
        }
        String message;
        switch(status) {
            case PackageInstaller.STATUS_FAILURE_ABORTED: message="安装已中止，系统未说明是否由你取消。";break;
            case PackageInstaller.STATUS_FAILURE_BLOCKED: message="系统阻止了安装，请检查应用安装权限。";break;
            case PackageInstaller.STATUS_FAILURE_STORAGE: message="安装空间不足。";break;
            case PackageInstaller.STATUS_FAILURE_CONFLICT: message="安装包与现有应用冲突。";break;
            case PackageInstaller.STATUS_FAILURE_INVALID: message="系统未认可这个安装包。";break;
            case PackageInstaller.STATUS_FAILURE_INCOMPATIBLE: message="此安装包与手机不兼容。";break;
            case PackageInstaller.STATUS_FAILURE_TIMEOUT: message="等待安装确认超时。";break;
            default: message="系统未完成安装。";
        }
        return message+"（系统状态 "+status+code+"）";
    }

    public static final class Result extends BroadcastReceiver {
        @Override public void onReceive(Context c,Intent data) {
            if(pending<0 || data.getIntExtra(PackageInstaller.EXTRA_SESSION_ID,-1)!=pending) return;
            int value=data.getIntExtra(PackageInstaller.EXTRA_STATUS,PackageInstaller.STATUS_FAILURE);
            Updater page=current.get();
            if(value==PackageInstaller.STATUS_PENDING_USER_ACTION) {
                Intent next=data.getParcelableExtra(Intent.EXTRA_INTENT);
                if(next!=null) {
                    if(page==null || !page.visible || page.closed) approval=next;
                    else page.confirmSession(next);
                    return;
                }
            }
            approval=null;
            pending=-1;
            if(page!=null && !page.closed) {
                if(value==PackageInstaller.STATUS_SUCCESS) page.finish();
                else page.retry(reason(value,data));
            }
        }
    }
}
