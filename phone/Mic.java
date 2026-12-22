package top.xinmatrix.secretarylab;

import android.app.*;
import android.content.*;
import android.content.pm.ServiceInfo;
import android.media.*;
import android.os.*;
import android.speech.tts.*;
import java.io.*;
import java.net.*;
import java.nio.charset.StandardCharsets;
import java.security.*;
import java.security.cert.*;
import java.text.SimpleDateFormat;
import java.util.*;
import javax.net.ssl.*;
import org.json.JSONObject;

public class Mic extends Service {
    static volatile String state="等待连接", metrics="等待电脑回执";
    static volatile boolean active, cloudMode, recordMode;
    private static final ArrayDeque<String> lines=new ArrayDeque<>();
    static synchronized String history(){return lines.isEmpty()?"尚无事件":String.join("\n\n",lines);}
    private static synchronized void log(String s){
        lines.addFirst(new SimpleDateFormat("HH:mm:ss",Locale.US).format(new Date())+"   "+s);
        while(lines.size()>35) lines.removeLast();
    }
    private volatile boolean finished, ready;
    private volatile Socket socket;
    private volatile int sent;
    private volatile long muteUntil;
    private PowerManager.WakeLock lock;
    private TextToSpeech engine;
    private Notification.Builder notice;
    private final Handler ui=new Handler(Looper.getMainLooper());

    @Override public IBinder onBind(Intent i){return null;}
    @Override public int onStartCommand(Intent i,int flags,int startId) {
        if(i==null || "stop".equals(i.getAction())) {stopSelf();return START_NOT_STICKY;}
        if(active) return START_NOT_STICKY;
        cloudMode=i.getBooleanExtra("cloud",false);
        recordMode=i.getBooleanExtra("archive",false);
        active=true;
        synchronized(Mic.class){lines.clear();}
        state="正在配对";
        metrics="配对通过后才会开麦";
        String pin=i.getStringExtra("pin");
        boolean cloud=cloudMode;
        NotificationManager nm=getSystemService(NotificationManager.class);
        nm.createNotificationChannel(new NotificationChannel("mic","收音状态",NotificationManager.IMPORTANCE_LOW));
        PendingIntent back=PendingIntent.getActivity(this,1,new Intent(this,Main.class),PendingIntent.FLAG_IMMUTABLE);
        PendingIntent stop=PendingIntent.getService(this,2,new Intent(this,Mic.class).setAction("stop"),PendingIntent.FLAG_IMMUTABLE);
        notice=new Notification.Builder(this,"mic").setSmallIcon(android.R.drawable.ic_btn_speak_now)
            .setCategory(Notification.CATEGORY_SERVICE).setOnlyAlertOnce(true).setLocalOnly(true)
            .setContentTitle("80 号 · 正在连接电脑").setContentText("配对成功后才会开麦")
            .setContentIntent(back).setOngoing(true).addAction(new Notification.Action.Builder(
                (android.graphics.drawable.Icon)null,"停止收音",stop).build());
        if(Build.VERSION.SDK_INT>=31)
            notice.setForegroundServiceBehavior(Notification.FOREGROUND_SERVICE_IMMEDIATE);
        try {
            if(Build.VERSION.SDK_INT>=30)
                startForeground(80,notice.build(),ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE);
            else startForeground(80,notice.build());
        } catch (SecurityException | IllegalStateException e) {
            log("系统禁止启动麦克风服务，请在前台检查权限");
            stopSelf();
            return START_NOT_STICKY;
        }
        lock=getSystemService(PowerManager.class).newWakeLock(PowerManager.PARTIAL_WAKE_LOCK,"Secretary:Mic");
        long limit = recordMode ? 86400000L : 600000L;
        lock.acquire(limit + 10000L);
        ui.postDelayed(()->{if(!finished){log("本轮已到时限");stopSelf();}},limit);
        if(cloud) setupVoice();
        new Thread(()->capture(pin,cloud),"capture").start();
        return START_NOT_STICKY;
    }

    private void setupVoice() {
        engine=new TextToSpeech(this,status->ui.post(()->{
            if(finished || engine==null || status!=TextToSpeech.SUCCESS) return;
            Set<Voice> voices=engine.getVoices();
            if(voices!=null) for(Voice v:voices){
                if(!v.isNetworkConnectionRequired() && "zh".equals(v.getLocale().getLanguage())
                   && engine.setVoice(v)==TextToSpeech.SUCCESS){ready=true;break;}
            }
            log(ready?"本地中文播报就绪":"未找到离线中文语音，使用文字回复");
        }));
    }
    private void speak(String text) {
        if(finished || !ready || engine==null) return;
        muteUntil=SystemClock.elapsedRealtime()+1100;
        if(engine.speak(text,TextToSpeech.QUEUE_FLUSH,null,"answer")==TextToSpeech.ERROR)
            log("本地播报不可用，请看文字");
    }
    private SSLSocket connect() throws Exception {
        String host;
        try(BufferedReader br=new BufferedReader(new InputStreamReader(getAssets().open("host")))){
            host=br.readLine();
        }
        KeyStore trust=KeyStore.getInstance(KeyStore.getDefaultType());
        trust.load(null,null);
        try(InputStream in=getAssets().open("peer.der")) {
            trust.setCertificateEntry("pc",CertificateFactory.getInstance("X.509").generateCertificate(in));
        }
        TrustManagerFactory tm=TrustManagerFactory.getInstance(TrustManagerFactory.getDefaultAlgorithm());
        tm.init(trust);
        SSLContext tls=SSLContext.getInstance("TLS");
        tls.init(null,tm.getTrustManagers(),null);
        Socket raw=new Socket();
        socket=raw;
        raw.connect(new InetSocketAddress(host,18443),5500);
        SSLSocket s=(SSLSocket)tls.getSocketFactory().createSocket(raw,host,18443,true);
        socket=s;
        SSLParameters params=s.getSSLParameters();
        params.setEndpointIdentificationAlgorithm("HTTPS");
        s.setSSLParameters(params);
        s.setSoTimeout(9000);
        s.setTcpNoDelay(true);
        s.startHandshake();
        return s;
    }
    private void capture(String pin,boolean cloud){
        AudioRecord mic=null;
        try(SSLSocket s=connect()){
            DataOutputStream out=new DataOutputStream(new BufferedOutputStream(s.getOutputStream()));
            BufferedReader in=new BufferedReader(new InputStreamReader(s.getInputStream(),StandardCharsets.UTF_8));
            String mode = recordMode ? (cloud ? "record-cloud" : "record") : (cloud ? "cloud" : "local");
            out.writeBytes(pin+" "+mode+"\n");out.flush();
            String first=in.readLine();
            if(!"OK".equals(first)){
                log("NO_ARCHIVE".equals(first)?"电脑未启用记录目录，未开始收音":
                    "BUSY".equals(first)?"电脑已有连接":"配对失败，请检查配对码、电脑和云端配置");return;
            }
            if(finished) return;
            int min=AudioRecord.getMinBufferSize(16000,AudioFormat.CHANNEL_IN_MONO,AudioFormat.ENCODING_PCM_16BIT);
            if(min<=0)throw new IOException("Audio unavailable");
            mic=new AudioRecord(MediaRecorder.AudioSource.MIC,16000,AudioFormat.CHANNEL_IN_MONO,
                AudioFormat.ENCODING_PCM_16BIT,Math.max(min*2,16000));
            if(mic.getState()!=AudioRecord.STATE_INITIALIZED) throw new IOException("Mic init");
            mic.startRecording();
            if(mic.getRecordingState()!=AudioRecord.RECORDSTATE_RECORDING) throw new IOException("Mic denied");
            if(finished) return;
            state=(recordMode?"电脑记录中":"收音中")+(cloud?" · 云端转写":" · 仅局域网");
            ui.post(()->{
                if(finished) return;
                notice.setContentTitle(recordMode?"80 号 · 收音并保存到电脑":"80 号 · 正在收音")
                    .setContentText(cloud?"有声片段发送到 DeepSeek":"仅局域网传输")
                    .setWhen(System.currentTimeMillis()).setUsesChronometer(true);
                try { getSystemService(NotificationManager.class).notify(80,notice.build()); }
                catch (SecurityException e) { log("通知权限已失效，停止收音"); stopSelf(); }
            });
            log("配对成功，开始采集 16 kHz 单声道");
            new Thread(()->receive(in),"receipts").start();
            byte[] frame=new byte[3200];
            while(!finished){
                int offset=0;
                while(offset<frame.length && !finished){
                    int n=mic.read(frame,offset,frame.length-offset,AudioRecord.READ_BLOCKING);
                    if(n<=0) throw new IOException("Capture interrupted");
                    offset+=n;
                }
                if(finished) break;
                long now=SystemClock.elapsedRealtime();
                if(ready && engine!=null && engine.isSpeaking())muteUntil=now+500;
                if(now<muteUntil)Arrays.fill(frame,(byte)0);
                out.writeInt(++sent);out.write(frame);out.flush();
            }
        }catch(Exception ex){
            if(!finished) log("连接或录音中断 · "+ex.getClass().getSimpleName()+"，请检查同一 Wi-Fi 和电脑服务");
        }finally{
            if(mic!=null)mic.release();
            if(!finished)ui.post(()->{if(!finished)stopSelf();});
        }
    }
    private void receive(BufferedReader in) {
        try{
            while(!finished){
                String line=in.readLine();
                if(line==null)break;
                JSONObject event=new JSONObject(line);
                if(event.has("frames")){
                    metrics="手机已发 "+sent+" 帧　电脑已收 "+event.getInt("frames")+" 帧\n"+
                        event.getInt("db")+" dBFS　分段 "+event.getInt("segments")+"　缺帧 "+event.getInt("lost")+
                        (recordMode?"\n电脑已加密保存 "+event.optInt("saved")+" 段":"");
                }else{
                    String msg=event.getString("text");
                    log(msg);
                    if(event.has("answer")){
                        String reply=event.getString("answer");
                        ui.post(()->speak(reply));
                    }
                }
            }
        }catch(Exception ex){ /* stop below */ }
        if(!finished)ui.post(()->{if(!finished){log("电脑连接已断开，停止收音");stopSelf();}});
    }
    @Override public void onDestroy(){
        finished=true;
        ready=false;
        ui.removeCallbacksAndMessages(null);
        Socket s=socket;
        if(s!=null)new Thread(()->{try{s.close();}catch(IOException ignored){}}).start();
        if(engine!=null){engine.stop();engine.shutdown();}
        if(lock!=null && lock.isHeld()) lock.release();
        stopForeground(STOP_FOREGROUND_REMOVE);
        active=false;
        state="已停止";
        log("收音已停止");
        super.onDestroy();
    }
}
