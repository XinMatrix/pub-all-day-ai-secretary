package top.xinmatrix.secretarylab;

import android.app.PendingIntent;
import android.content.*;
import android.content.pm.*;
import android.net.Uri;
import android.os.*;
import android.provider.Settings;
import android.view.View;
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
    private TextView status;
    private Button action;
    private ProgressBar bar;
    private volatile boolean visible;
    private boolean settings;
    private volatile boolean closed;
    private volatile SSLSocket active;
    private JSONObject offer;

    @Override protected void onCreate(Bundle state) {
        super.onCreate(state);
        label(column,"应用更新",27);
        status=label(column,getIntent().getBooleanExtra("linked",false)?"已连接电脑，正在检查版本…":"正在检查版本…",16);
        bar=new ProgressBar(this,null,android.R.attr.progressBarStyleHorizontal);
        column.addView(bar,-1,-2);
        bar.setVisibility(View.GONE);
        action=button(column,"检查更新",v->check());
        action.setVisibility(View.GONE);
        label(column,"从已连接的电脑获取安装包。更新会保留配对和手机里的记录。",14);
        if(pending<0) check();
    }

    @Override protected void onResume() {
        super.onResume();
        visible=true;
        current=new WeakReference<>(this);
        if(approval!=null) {
            Intent next=approval;
            approval=null;
            try {startActivity(next);}
            catch(Exception e) {failed("无法打开系统安装页，请重试。");}
        } else if(pending>=0) {
            status.setText("请在系统页面确认更新。");
        } else if(settings) {
            settings=false;
            if(getPackageManager().canRequestPackageInstalls()) download();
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

    private void check() {
        offer=null;
        action.setVisibility(View.GONE);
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
                        status.setText("电脑已连接 · 当前版本 "+installed.versionName+"\n已是最新版本。");
                    else failed("安装包信息不匹配，请检查电脑上的版本。");
                });
            } catch(Exception e) {ui(()->failed("联系不上电脑，请检查连接后再试。"));}
            finally {active=null;}
        });
    }

    private void failed(String text) {
        status.setText(text);
        bar.setVisibility(View.GONE);
        action.setText("重新检查");
        action.setOnClickListener(v->{status.setText("正在检查版本…");check();});
        action.setVisibility(View.VISIBLE);
    }

    private void showOffer() {
        if(offer==null) {check();return;}
        status.setText("发现新版本 "+offer.optString("name")+
            String.format(Locale.ROOT,"  ·  %.1f MB",offer.optLong("size")/1e6)+
            "\n使用当前网络下载，建议连接 Wi-Fi。首次更新请允许本应用安装更新。");
        action.setText("下载并更新");
        action.setVisibility(View.VISIBLE);
        action.setOnClickListener(v->{
            if(Mic.active) {status.setText("请先停止聆听，再更新应用。");return;}
            if(getPackageManager().canRequestPackageInstalls()) {download();return;}
            settings=true;
            try {startActivity(new Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
                                         Uri.parse("package:"+getPackageName())));}
            catch(Exception e) {settings=false;failed("请在系统设置里允许本应用安装更新。");}
        });
    }

    private void download() {
        if(!visible || offer==null || !Assistant.unlocked(this) || Mic.active) return;
        action.setVisibility(View.GONE);
        bar.setVisibility(View.VISIBLE);
        bar.setProgress(0);
        status.setText("正在从电脑下载…");
        JSONObject selected=offer;
        IO.execute(()->{
            File file=null;
            try {
                file=File.createTempFile("release-",".apk",getCacheDir());
                fetch(file,selected);
                ui(()->status.setText("正在核对安装包和签名…"));
                verify(this,file,selected);
                install(file);
            } catch(SecurityException e) {
                ui(()->failed("安装包校验未通过，已停止更新。"));
            } catch(Exception e) {
                ui(()->failed("更新未完成，请检查电脑连接和手机可用空间。"));
            } finally {
                active=null;
                if(file!=null) file.delete();
            }
        });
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
                    ui(()->{bar.setProgress(percent);status.setText("正在下载  "+percent+"%");});
                }
            }
        }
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

    public static final class Result extends BroadcastReceiver {
        @Override public void onReceive(Context c,Intent data) {
            if(pending<0 || data.getIntExtra(PackageInstaller.EXTRA_SESSION_ID,-1)!=pending) return;
            int value=data.getIntExtra(PackageInstaller.EXTRA_STATUS,PackageInstaller.STATUS_FAILURE);
            Updater page=current.get();
            if(value==PackageInstaller.STATUS_PENDING_USER_ACTION) {
                Intent next=data.getParcelableExtra(Intent.EXTRA_INTENT);
                if(next!=null) {
                    if(page==null || !page.visible || page.closed) approval=next;
                    else try {page.startActivity(next);} catch(Exception e) {page.failed("请重新确认系统安装。");}
                    return;
                }
            }
            approval=null;
            pending=-1;
            if(page!=null && !page.closed) {
                if(value==PackageInstaller.STATUS_SUCCESS) page.finish();
                else page.failed(value==PackageInstaller.STATUS_FAILURE_ABORTED?"已取消更新。":"系统未能安装，原版本仍可使用。");
            }
        }
    }
}
