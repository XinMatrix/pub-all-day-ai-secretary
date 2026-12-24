package top.xinmatrix.secretarylab;

import android.Manifest;
import android.app.AlertDialog;
import android.content.*;
import android.content.pm.PackageManager;
import android.net.*;
import android.net.wifi.*;
import android.os.*;
import android.widget.*;
import java.io.*;
import java.net.Proxy;
import java.net.URL;
import java.util.concurrent.*;
import javax.net.ssl.HttpsURLConnection;

/** The selected access point is authorized for this page only. No default-route requests. */
public final class ObsUpload extends LocalPage {
    private final Handler main=new Handler(Looper.getMainLooper());
    private final ExecutorService work=Executors.newSingleThreadExecutor();
    private ConnectivityManager cm;
    private WifiManager wifi;
    private TextView state,network,account;
    private Button start,scan,photo,video,approve;
    private Uri image,clip;
    private ObsTransfer batch;
    private volatile String trusted;
    private volatile boolean visible,closed;
    private volatile HttpsURLConnection active;
    private volatile Network route;
    private boolean prepared,busy,queued,registered;
    private int attempts;

    private static final class Refused extends IOException {}
    private static final class Paused extends IOException {}

    private final ConnectivityManager.NetworkCallback changes=new ConnectivityManager.NetworkCallback() {
        @Override public void onLost(Network n) {
            if(n.equals(route)) interrupt();
            main.post(ObsUpload.this::resume);
        }
        @Override public void onCapabilitiesChanged(Network n,NetworkCapabilities caps) {
            if(route!=null && (!n.equals(route) || !allowed(caps))) interrupt();
            main.post(ObsUpload.this::resume);
        }
    };

    @Override protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        cm=getSystemService(ConnectivityManager.class);
        wifi=getApplicationContext().getSystemService(WifiManager.class);
        label(column,"传到电脑",26);
        label(column,"只用这次确认的 Wi-Fi。切网或锁屏会暂停，回来后继续。退出本页会放弃未完成的任务。",14);
        LinearLayout box=card("1   确认家里的 Wi-Fi","系统需要精确位置权限来辨认热点。不会读取 GPS 坐标。");
        network=label(box,"尚未确认",14);
        approve=button(box,"确认当前 Wi-Fi",v->approveWifi());
        box=card("2   让电脑接收","请保管好恢复密码。电脑将加密暂存密码，接收完成或过期清理。");
        scan=button(box,"连接电脑",v->requestTicket());
        account=label(box,"",14);
        box=card("3   选择两个本机样本","一张 JPG 或 PNG，一段 MP4。每个最多 32 MiB。");
        photo=button(box,"选图片",v->pick(11));
        video=button(box,"选视频",v->pick(12));
        state=label(column,"准备好后，文件将在手机上加密，再传到华为云。",14);
        start=button(column,"确认并上传",v->{
            if(queued) {queued=false;interrupt();state.setText("已暂停");refresh();return;}
            if(batch==null || trusted==null || image==null || clip==null) {
                state.setText("请先确认 Wi-Fi、连接电脑并选齐两个文件。");return;
            }
            new AlertDialog.Builder(this).setTitle("上传这两个文件？")
                .setMessage("请核对云端存储桶\n"+batch.bucket+"\n\n会产生云服务费用。请保持本页打开。")
                .setPositiveButton("开始",(d,w)->{queued=true;attempts=0;refresh();resume();})
                .setNegativeButton("取消",null).show();
        });
        tint(start,ACCENT,DARK);
    }

    private void requestTicket() {
        if(trusted==null || !trusted.equals(accessPoint(cm.getActiveNetwork()))) {
            state.setText("请先确认当前 Wi-Fi。");return;
        }
        LinearLayout form=new LinearLayout(this);
        form.setOrientation(LinearLayout.VERTICAL);
        EditText password=new EditText(this), repeat=new EditText(this);
        for(EditText input:new EditText[]{password,repeat}) {
            input.setInputType(android.text.InputType.TYPE_CLASS_TEXT|android.text.InputType.TYPE_TEXT_VARIATION_PASSWORD);
            input.setHint(input==password?"恢复密码，至少 10 位":"再输入一次");
            input.setImportantForAutofill(android.view.View.IMPORTANT_FOR_AUTOFILL_NO);
            form.addView(input);
        }
        AlertDialog dialog=new AlertDialog.Builder(this).setTitle("开启一小时接收")
            .setMessage("现在会访问付费云存储。还没有传照片和视频。续传请用相同密码。")
            .setView(form).setNegativeButton("取消",null).setPositiveButton("同意并连接",(d,w)->{
                String value=password.getText().toString();
                boolean match=value.equals(repeat.getText().toString());
                password.setText("");repeat.setText("");
                if(!match||value.length()<10||value.length()>128) {
                    state.setText("请两次输入相同的 10 到 128 位密码。");return;
                }
                if(!visible||!Assistant.unlocked(this)||!trusted.equals(accessPoint(cm.getActiveNetwork()))) return;
                busy=true;refresh();state.setText("正在联系电脑…");
                work.execute(()->{
                    try {
                        org.json.JSONObject req=new org.json.JSONObject().put("op","receive").put("password",value);
                        ObsTransfer next=new ObsTransfer(Today.call(this,req).getString("ticket"));
                        main.post(()->{
                            if(closed){next.close();return;}
                            if(batch!=null) batch.close();
                            batch=next;prepared=false;busy=false;account.setText("目标桶  "+batch.bucket);
                            state.setText("已连接，请选择文件并核对目标桶。");refresh();
                        });
                    } catch(Exception e) {
                        main.post(()->{
                            if(closed)return;
                            busy=false;state.setText("连接失败，请核对电脑配置或使用上次的恢复密码。");refresh();
                        });
                    }
                });
            }).create();
        dialog.getWindow().addFlags(android.view.WindowManager.LayoutParams.FLAG_SECURE);
        dialog.show();
    }

    private void pick(int code) {
        Intent picker=new Intent(Intent.ACTION_OPEN_DOCUMENT).addCategory(Intent.CATEGORY_OPENABLE)
            .putExtra(Intent.EXTRA_LOCAL_ONLY,true).setType(code==11?"image/*":"video/mp4");
        if(code==11) picker.putExtra(Intent.EXTRA_MIME_TYPES,new String[]{"image/jpeg","image/png"});
        startActivityForResult(picker,code);
    }

    @Override protected void onActivityResult(int req,int result,Intent data) {
        super.onActivityResult(req,result,data);
        if(result!=RESULT_OK || data==null || queued || busy) return;
        if(req==10) {
            try {
                ObsTransfer next=new ObsTransfer(data.getStringExtra("ticket"));
                if(batch!=null) batch.close();
                prepared=false;batch=next;account.setText("目标桶  "+batch.bucket);
            } catch(Exception bad) {state.setText("接收码无效，请重新扫描。");}
        } else if(data.getData()!=null && "content".equals(data.getData().getScheme())) {
            if(req==11) {image=data.getData();photo.setText("已选图片");}
            if(req==12) {clip=data.getData();video.setText("已选视频");}
        }
    }

    static boolean allowed(NetworkCapabilities caps) {
        return caps!=null && caps.hasTransport(NetworkCapabilities.TRANSPORT_WIFI)
            && !caps.hasTransport(NetworkCapabilities.TRANSPORT_CELLULAR)
            && !caps.hasTransport(NetworkCapabilities.TRANSPORT_VPN)
            && caps.hasCapability(NetworkCapabilities.NET_CAPABILITY_NOT_VPN)
            && caps.hasCapability(NetworkCapabilities.NET_CAPABILITY_NOT_METERED)
            && caps.hasCapability(NetworkCapabilities.NET_CAPABILITY_VALIDATED)
            && caps.hasCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET);
    }

    @SuppressWarnings("deprecation")
    private String accessPoint(Network n) {
        try {
            if(n==null || !n.equals(cm.getActiveNetwork()) || !allowed(cm.getNetworkCapabilities(n))
                || checkSelfPermission(Manifest.permission.ACCESS_FINE_LOCATION)!=PackageManager.PERMISSION_GRANTED)
                return null;
            WifiInfo info=wifi.getConnectionInfo();
            String ssid=info.getSSID(),mac=info.getBSSID();
            if(mac==null || !mac.matches("(?i)([0-9a-f]{2}:){5}[0-9a-f]{2}")
                || mac.equals("02:00:00:00:00:00") || mac.equals("00:00:00:00:00:00")
                || ssid==null || ssid.equals(WifiManager.UNKNOWN_SSID)) return null;
            return ssid+"\n"+mac;
        } catch(Exception ignored) {return null;}
    }

    private void approveWifi() {
        if(checkSelfPermission(Manifest.permission.ACCESS_FINE_LOCATION)!=PackageManager.PERMISSION_GRANTED) {
            requestPermissions(new String[]{Manifest.permission.ACCESS_COARSE_LOCATION,
                Manifest.permission.ACCESS_FINE_LOCATION},21);return;
        }
        String id=accessPoint(cm.getActiveNetwork());
        if(id==null) {
            network.setText("请连接非计费 Wi-Fi、打开系统定位并确认网络可用。VPN 或无法辨认的网络会暂停。");
            return;
        }
        String name=id.substring(0,id.lastIndexOf('\n'));
        new AlertDialog.Builder(this).setTitle("这是你的 Wi-Fi 吗？").setMessage(name+"\n仅允许这个接入点。")
            .setPositiveButton("是",(d,w)->{trusted=id;network.setText("已确认  "+name);})
            .setNegativeButton("取消",null).show();
    }

    @Override public void onRequestPermissionsResult(int req,String[] names,int[] grants) {
        super.onRequestPermissionsResult(req,names,grants);
        if(req!=21) return;
        if(checkSelfPermission(Manifest.permission.ACCESS_FINE_LOCATION)==PackageManager.PERMISSION_GRANTED)
            approveWifi();
        else network.setText("没有精确位置权限，无法确认热点，已禁止上传。");
    }

    private void refresh() {
        start.setEnabled(!busy || queued);
        start.setText(queued?"暂停上传":"确认并上传");
        for(Button b:new Button[]{photo,video,approve,scan}) b.setEnabled(!busy && !queued && !prepared);
        scan.setEnabled(!busy && !queued);
    }

    private void interrupt() {
        route=null;
        HttpsURLConnection c=active;
        if(c!=null) c.disconnect();
    }

    private void resume() {
        main.removeCallbacks(retry);
        if(closed || !visible || !queued || busy) return;
        Network n=cm.getActiveNetwork();
        if(trusted==null || !trusted.equals(accessPoint(n))) {
            state.setText("已暂停，正在等待刚才确认的 Wi-Fi。");
            main.postDelayed(retry,4000);return;
        }
        route=n;busy=true;refresh();
        state.setText("正在加密所选文件…");
        work.execute(()->upload(n));
    }

    private final Runnable retry=this::resume;

    private void upload(Network network) {
        String message;
        boolean success=false,again=false;
        try {
            if(!prepared) {
                try(InputStream a=getContentResolver().openInputStream(image);
                    InputStream b=getContentResolver().openInputStream(clip)) {
                    batch.prepare(getCacheDir(),a,b);
                }
                prepared=true;
            }
            batch.send(new BoundLink(network));
            success=true;message="两份文件已上传。长按聆听，打开「今天与提醒」查看进度。";
        } catch(ObsTransfer.Expired | Refused denied) {
            message="授权过期或服务拒绝，请重新连接。";
        } catch(Exception error) {
            again=prepared;
            message=again?"网络中断，等待原 Wi-Fi 后重试。":"请核对文件类型、大小和本机可用空间，再重新连接。";
            if(!prepared) batch.close();
        } finally {route=null;}
        boolean done=success,wait=again;
        String note=message;
        main.post(()->{
            if(closed) return;
            busy=false;
            if(!prepared) {batch=null;account.setText("");}
            if(done) {
                batch.close();batch=null;queued=false;
                state.setText(note);start.setEnabled(false);start.setText("上传完成");
                return;
            }
            if(!queued) {refresh();return;}
            if(wait && (trusted.equals(accessPoint(cm.getActiveNetwork())) ? ++attempts<=4 : true)) {
                state.setText(note);
                main.postDelayed(retry,4000);
            } else {
                queued=false;state.setText(wait?"已暂停，点击可继续上传。":note);
            }
            refresh();
        });
    }

    private final class BoundLink implements ObsTransfer.Transport {
        final Network selected;
        BoundLink(Network network) {selected=network;}
        private void verify() throws Paused {
            if(!visible || !selected.equals(route) || !trusted.equals(accessPoint(selected))) throw new Paused();
        }
        public void report(String text) {main.post(()->{if(!closed && queued) state.setText(text);});}
        public byte[] get(URL url) throws Exception {return request(url,null);}
        public void put(URL url,byte[] body) throws Exception {request(url,body);}

        private byte[] request(URL url,byte[] body) throws Exception {
            verify();
            HttpsURLConnection http=(HttpsURLConnection)selected.openConnection(url,Proxy.NO_PROXY);
            active=http;
            try {
                http.setInstanceFollowRedirects(false);
                http.setUseCaches(false);
                http.setConnectTimeout(10000);
                http.setReadTimeout(20000);
                http.setRequestProperty("Connection","close");
                verify();
                if(body!=null) {
                    http.setRequestMethod("PUT");
                    http.setRequestProperty("Content-Type","application/octet-stream");
                    http.setDoOutput(true);
                    http.setFixedLengthStreamingMode(body.length);
                    try(OutputStream out=http.getOutputStream()) {
                        for(int i=0;i<body.length;i+=65536) {
                            verify();
                            out.write(body,i,Math.min(65536,body.length-i));
                        }
                    }
                }
                verify();
                int status=http.getResponseCode();
                if(status>=300 && status<500) throw new Refused();
                if(status<200 || status>=300) throw new IOException("OBS unavailable");
                if(body!=null) return null;
                try(InputStream in=http.getInputStream()) {
                    ByteArrayOutputStream result=new ByteArrayOutputStream();
                    byte[] buf=new byte[4096];int length;
                    while((length=in.read(buf))!=-1) {
                        if(result.size()+length>65536) throw new IOException("Grant too large");
                        result.write(buf,0,length);
                    }
                    return result.toByteArray();
                }
            } finally {active=null;http.disconnect();}
        }
    }

    @Override protected void onResume() {
        super.onResume(); visible=true;
        try {cm.registerDefaultNetworkCallback(changes);registered=true;} catch(Exception ignored) {}
        resume();
    }
    @Override protected void onPause() {
        visible=false;interrupt();main.removeCallbacks(retry);
        if(registered) {cm.unregisterNetworkCallback(changes);registered=false;}
        super.onPause();
    }
    @Override protected void onDestroy() {
        closed=true;interrupt();main.removeCallbacks(retry);
        work.execute(()->{if(batch!=null) batch.close();});
        work.shutdown();super.onDestroy();
    }
}
