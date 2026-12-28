package top.xinmatrix.secretarylab;

import android.app.*;
import android.content.*;
import android.content.pm.ServiceInfo;
import android.media.*;
import android.media.audiofx.AcousticEchoCanceler;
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
    static volatile boolean capturing, active, cloudMode, recordMode;
    static volatile int inputLevel;
    static volatile long heardUntil;
    static int waveLevel(long now){
        return capturing && !reconnecting && !speaking && now<heardUntil ? inputLevel : 0;
    }

    // Previews are volatile UI state, never an entry in the encrypted speech log.
    // Keep successive clips separate while the previous final is in flight.
    static final class Partial {
        final String text;
        final long until;
        Partial(String text,long until){this.text=text;this.until=until;}
    }
    static final class Previews {
        private final LinkedHashMap<String,Partial> pending=new LinkedHashMap<>();
        synchronized void update(String key,String text,long now){
            if(ChatText.emptySpeech(text)){pending.remove(key);return;}
            pending.put(key,new Partial(text,now+30000));
            if(pending.size()>8)pending.remove(pending.keySet().iterator().next());
        }
        synchronized void closeClip(String key,long now){
            Partial last=pending.get(key);
            if(last!=null)pending.put(key,new Partial(last.text,now+30000));
        }
        synchronized void clear(){pending.clear();}
        synchronized void remove(String key){pending.remove(key);}
        synchronized List<Partial> current(long now,org.json.JSONArray saved){
            if(pending.isEmpty())return Collections.emptyList();
            if(saved!=null){
                for(int i=saved.length()-1;i>=0 && !pending.isEmpty();i--)
                    pending.remove(saved.optJSONObject(i).optString("caption"));
            }
            pending.values().removeIf(p->now>=p.until);
            return new ArrayList<>(pending.values());
        }
    }
    static final Previews previews=new Previews();
    static volatile String listeningMode="";
    static volatile boolean speaking, bargeMode;
    static volatile boolean inChat, thinking;
    static volatile String conversation="";
    private long lastProblem;
    private void problem(String text,int token) {
        ui.post(()->{
            long now=SystemClock.elapsedRealtime();
            if(finished || token!=generation || !Assistant.visible || !Assistant.unlocked(this)
                    || (lastProblem!=0 && now-lastProblem<10000)) return;
            lastProblem=now;
            android.widget.Toast.makeText(this,text,android.widget.Toast.LENGTH_LONG).show();
        });
    }

    private static volatile boolean leaveRequested, leaving;
    static void requestLeave() {
        if(active && cloudMode && !leaving) {
            leaving=true;
            leaveRequested=true;
            conversation="正在结束对话…";
        }
    }
    private static volatile boolean manualCut;
    static void requestCut() { if(active && speaking && bargeMode) manualCut=true; }
    private static final ArrayDeque<String> lines=new ArrayDeque<>();
    static synchronized String history(){return lines.isEmpty()?"尚无事件":String.join("\n\n",lines);}
    private static synchronized void log(String s){
        lines.addFirst(new SimpleDateFormat("HH:mm:ss",Locale.US).format(new Date())+"   "+s);
        while(lines.size()>35) lines.removeLast();
    }
    static volatile boolean usingHeadset;
    private volatile LiveHeadset device;
    private final java.util.concurrent.atomic.AtomicBoolean keyWake=new java.util.concurrent.atomic.AtomicBoolean();
    static void wakeFromKey(){
        Mic service=running;
        if(service==null || !capturing || !usingHeadset || reconnecting || leaving)return;
        if(speaking){requestCut();return;}
        if(!inChat)service.keyWake.set(true);
    }
    private void stopPlayback(){
        if(device!=null)device.cut();
        if(engine!=null)engine.stop();
    }
    private volatile boolean finished, ready;
    private volatile boolean privatePlayback;
    private boolean assistantMode;
    private static volatile Mic running;
    private volatile String noticeId;
    private boolean noticePlayed;

    private synchronized void endNotice(boolean interrupted){
        String id=noticeId;
        if(id==null)return;
        noticeId=null;
        if(id.startsWith("advice-")&&(noticePlayed||interrupted))
            Today.receipt(this,id.substring(7),interrupted?"interrupted":"ended");
        noticePlayed=false;
    }
    private synchronized void noticePlaying(String id){
        if(!noticePlayed&&id.equals(noticeId)&&id.startsWith("advice-")){
            noticePlayed=true;
            Today.receipt(this,id.substring(7),"playing");
        }
    }
    static Mic noticeSession(){
        Mic s=running;
        if(s==null || s.finished || !s.assistantMode || !active || !capturing || !usingHeadset
            || leaving || reconnecting || speaking || inChat || thinking || s.mediaHeld || s.cuePlaying
            || !s.ready || s.engine==null || s.device==null || s.device.playing() || s.privatePlayback
            || SystemClock.elapsedRealtime()<Math.max(heardUntil,s.muteUntil))return null;
        return s;
    }
    synchronized boolean playNotice(String id,String speech){
        if(this!=noticeSession() || !WechatNotice.locked(this))return false;
        LiveHeadset target=device;
        if(target==null)return false;
        noticePlayed=false;
        noticeId=id;
        privatePlayback=true;
        muteUntil=SystemClock.elapsedRealtime()+1800;
        if(target.speak(engine,speech,false))return true;
        noticeId=null;
        privatePlayback=false;
        return false;
    }
    synchronized void cancelNotice(String id){
        if(id.equals(noticeId)){
            endNotice(true);
            if(device!=null)device.cut();
        }
    }

    static String reminderSpeech(boolean headset,String level,String text){
        return headset ? Reminder.label(level)+"，"+text : "有一条提醒到时间了，请查看手机。";
    }
    static void announceReminder(String id,long fired,String level,String text){
        Assistant.UI.post(new Runnable(){
            int tries=0;
            public void run(){
                Mic service=running;
                if(service==null || service.finished || !service.assistantMode || leaving)return;
                if(Reminder.active(service,id)!=fired)return;
                if(!service.ready || reconnecting || !capturing || speaking || thinking || service.cuePlaying ||
                        (service.device!=null && service.device.playing()) || SystemClock.elapsedRealtime()<service.muteUntil){
                    if(++tries<60)Assistant.UI.postDelayed(this,500);
                    return;
                }
                boolean headset=usingHeadset && service.device!=null;
                if(headset)service.privatePlayback=true;
                service.speak(reminderSpeech(headset,level,text),headset && "normal".equals(level));
            }
        });
    }
    private volatile Socket socket;
    volatile int sent;
    static volatile boolean reconnecting;
    private volatile int generation;
    private volatile AudioLink link;
    private volatile long muteUntil, cueUntil;
    private int lastWake;
    private String waiting = "等待唤醒 · 请看电脑面板";
    private final java.util.concurrent.atomic.AtomicInteger cueReceipt =
        new java.util.concurrent.atomic.AtomicInteger();
    private volatile boolean cuePlaying;
    private final short[] cue = WakeTone.samples();
    private PowerManager.WakeLock lock;
    private final MediaGuard mediaGuard = new MediaGuard();
    private volatile boolean mediaHeld;
    private TextToSpeech engine;
    private Notification.Builder notice;
    private final Handler ui=new Handler(Looper.getMainLooper());

    @Override public IBinder onBind(Intent i){return null;}
    @Override public int onStartCommand(Intent i,int flags,int startId) {
        if(i==null || "stop".equals(i.getAction())) {stopSelf();return START_NOT_STICKY;}
        if(active) return START_NOT_STICKY;
        usingHeadset=i.getBooleanExtra("headset",false);
        String mode=i.getStringExtra("mode");
        if(mode==null){stopSelf();return START_NOT_STICKY;}
        assistantMode="assist-full/3".equals(mode) || "assist-both/3".equals(mode) || "assist/3".equals(mode) || "assist-ai/3".equals(mode) || "assist-auto/3".equals(mode);
        cloudMode=bargeMode=assistantMode || mode.endsWith("-chat");
        recordMode="record".equals(mode);
        mediaGuard.reset();
        mediaHeld=false;
        inChat=thinking=leaveRequested=leaving=false;
        conversation="正在连接";
        speaking=manualCut=false;
        listeningMode=mode;
        active=true;
        synchronized(Mic.class){lines.clear();}
        state="正在连接";
        metrics="连接后才会开麦";
        boolean cloud=cloudMode;
        NotificationManager nm=getSystemService(NotificationManager.class);
        nm.createNotificationChannel(new NotificationChannel("mic","收音状态",NotificationManager.IMPORTANCE_LOW));
        PendingIntent back=PendingIntent.getActivity(this,1,new Intent(this,Main.class),PendingIntent.FLAG_IMMUTABLE);
        PendingIntent stop=PendingIntent.getService(this,2,new Intent(this,Mic.class).setAction("stop"),PendingIntent.FLAG_IMMUTABLE);
        notice=new Notification.Builder(this,"mic").setSmallIcon(android.R.drawable.ic_btn_speak_now)
            .setCategory(Notification.CATEGORY_SERVICE).setOnlyAlertOnce(true).setLocalOnly(true)
            .setContentTitle("个人AI秘书 · 正在连接电脑").setContentText(usingHeadset?"连接后使用耳麦板，不开手机麦克风":"连接后才会使用麦克风")
            .setContentIntent(back).setOngoing(true).addAction(new Notification.Action.Builder(
                (android.graphics.drawable.Icon)null,"停止收音",stop).build());
        if(Build.VERSION.SDK_INT>=31)
            notice.setForegroundServiceBehavior(Notification.FOREGROUND_SERVICE_IMMEDIATE);
        try {
            if(usingHeadset && Build.VERSION.SDK_INT>=29)
                startForeground(80,notice.build(),ServiceInfo.FOREGROUND_SERVICE_TYPE_CONNECTED_DEVICE);
            else if(Build.VERSION.SDK_INT>=30)
                startForeground(80,notice.build(),ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE);
            else startForeground(80,notice.build());
        } catch (SecurityException | IllegalStateException e) {
            log("系统禁止启动麦克风服务，请在前台检查权限");
            stopSelf();
            return START_NOT_STICKY;
        }
        // Consume the one-shot selection only after foreground startup succeeded.
        getSharedPreferences("choices",MODE_PRIVATE).edit().remove("nextListeningMode").apply();
        lock=getSystemService(PowerManager.class).newWakeLock(PowerManager.PARTIAL_WAKE_LOCK,"Secretary:Mic");
        lock.acquire(86410000L);
        if(usingHeadset){
            HeadsetStandby.Link standby=HeadsetStandby.take();
            if(standby==null){
                problem("耳麦待机连接已断开，请先重新连接。");
                stopSelf();
                return START_NOT_STICKY;
            }
            device=new LiveHeadset(this,standby);
        }
        if(cloud) setupVoice();
        new Thread(()->capture(mode,cloud),"capture").start();
        return START_NOT_STICKY;
    }

    static List<Voice> voiceOrder(Set<Voice> voices,String preferred,String system){
        ArrayList<Voice> local=new ArrayList<>();
        if(voices!=null)for(Voice v:voices)
            if(!v.isNetworkConnectionRequired() && "zh".equals(v.getLocale().getLanguage()))local.add(v);
        local.sort(Comparator.comparingInt((Voice v)->v.getName().equals(preferred)?0:
                v.getName().equals(system)?1:"CN".equals(v.getLocale().getCountry())?2:3)
            .thenComparing(Voice::getName));
        return local;
    }
    private void setupVoice() {
        engine=new TextToSpeech(this,status->ui.post(()->{
            if(finished || engine==null || status!=TextToSpeech.SUCCESS) return;
            if(device!=null)engine.setOnUtteranceProgressListener(device);
            android.content.SharedPreferences prefs=getSharedPreferences("local-voice",MODE_PRIVATE);
            String previous=prefs.getString("speaker","");
            Voice system=engine.getDefaultVoice();
            for(Voice v:voiceOrder(engine.getVoices(),previous,system==null?"":system.getName())){
                if(engine.setVoice(v)==TextToSpeech.SUCCESS){
                    ready=true;
                    if(previous.isEmpty())prefs.edit().putString("speaker",v.getName()).apply();
                    else if(!previous.equals(v.getName()))log("上次音色不可用，本次使用备用中文语音");
                    break;
                }
            }
            log(ready?"本地中文播报就绪":"未找到离线中文语音，使用文字回复");
        }));
    }
    void localReply(String text){if(running==this && !finished)speak(text);}
    private void speak(String text) {
        speak(text,false);
    }
    private void speak(String text,boolean quiet) {
        endNotice(true);
        if(finished || leaving || !ready || engine==null) return;
        muteUntil=SystemClock.elapsedRealtime()+1100;
        if(device!=null ? !device.speak(engine,text,quiet) :
                engine.speak(text,TextToSpeech.QUEUE_FLUSH,null,"answer")==TextToSpeech.ERROR)
            log("本地播报不可用，请看文字");
    }
    private void confirmWake(int id) {
        if (finished || leaving || !cloudMode || id<=lastWake) return;
        lastWake=id;
        SpeechLog.beginRound(this,recordMode);
        ui.post(()->{
            if(!finished && Assistant.draft==null && !Assistant.sending) Assistant.clear();
        });
        inChat=true;
        conversation="已唤醒 · 听完双响请说";
        cuePlaying=true;
        new Thread(()->{
            boolean ok=false;
            AudioTrack track=null;
            try {
                if(device!=null){
                    cueUntil=SystemClock.elapsedRealtime()+610;
                    ok=device.chime(cue);
                    return;
                }
                AudioManager audio=getSystemService(AudioManager.class);
                if (finished || leaving || audio==null || audio.isStreamMute(AudioManager.STREAM_MUSIC)
                        || audio.getStreamVolume(AudioManager.STREAM_MUSIC)==0) return;
                track=new AudioTrack.Builder()
                    .setAudioAttributes(new AudioAttributes.Builder()
                        .setUsage(AudioAttributes.USAGE_MEDIA)
                        .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION).build())
                    .setAudioFormat(new AudioFormat.Builder().setSampleRate(WakeTone.RATE)
                        .setChannelMask(AudioFormat.CHANNEL_OUT_MONO)
                        .setEncoding(AudioFormat.ENCODING_PCM_16BIT).build())
                    .setTransferMode(AudioTrack.MODE_STATIC).setBufferSizeInBytes(cue.length*2).build();
                if(track.write(cue,0,cue.length)!=cue.length || finished || leaving) return;
                long start=SystemClock.elapsedRealtime();
                cueUntil=start+550;
                track.play();
                while(!finished && !leaving && SystemClock.elapsedRealtime()-start<900) {
                    if(track.getPlaybackHeadPosition()>=cue.length) { ok=true;break; }
                    SystemClock.sleep(10);
                }
            } catch(InterruptedException interrupted) {
                Thread.currentThread().interrupt();
            } catch(RuntimeException ignored) {
                // Capture and the active conversation are independent of playback.
            } finally {
                if(track!=null)track.release();
                cuePlaying=false;
                if(!finished && !leaving) {
                    cueReceipt.set(0x10000000 | ((id & 127)<<20) | (ok?0:0x08000000));
                    log(ok?(device!=null?"双响已发往耳麦板 · 请说":"双响播放完成 · 请说"):"未确认双响 · 可直接说");
                    if(inChat)conversation="已唤醒 · 请说";
                }
            }
        },"wake-tone").start();
    }

    private void problem(String message) {
        long turn=Assistant.screen;
        Assistant.UI.post(() -> Assistant.display(turn,message,null));
    }

    private void capture(String mode,boolean cloud){
        AudioRecord mic=null;
        AcousticEchoCanceler echo=null;
        try (AudioLink transport=new AudioLink(this,mode,cloud);
             LocalVoice voice=new LocalVoice(this)) {
            link=transport;
            Assistant.retryReceipts(getApplicationContext());
            if (finished) return;
            if(device!=null)device.connect();
            if(finished)return;
            recordMode=transport.prepare();
            if(finished) return;
            ui.postDelayed(()->{if(!finished){log("本轮已到时限");stopSelf();}},
                recordMode ? 86400000L : 600000L);
            conversation=waiting;
            if(device!=null){
                device.start();
            }else{
                int min=AudioRecord.getMinBufferSize(16000,AudioFormat.CHANNEL_IN_MONO,AudioFormat.ENCODING_PCM_16BIT);
                if(min<=0)throw new IOException("Audio unavailable");
                mic=new AudioRecord(bargeMode ? MediaRecorder.AudioSource.VOICE_COMMUNICATION :
                    MediaRecorder.AudioSource.MIC,16000,AudioFormat.CHANNEL_IN_MONO,
                    AudioFormat.ENCODING_PCM_16BIT,Math.max(min*2,16000));
                if(mic.getState()!=AudioRecord.STATE_INITIALIZED) throw new IOException("Mic init");
                if(bargeMode) {
                    boolean enabled=false;
                    try {
                        if(AcousticEchoCanceler.isAvailable())
                            echo=AcousticEchoCanceler.create(mic.getAudioSessionId());
                        if(echo!=null){ echo.setEnabled(true); enabled=echo.getEnabled(); }
                    } catch(RuntimeException ignored) { }
                    log(enabled?"系统回声消除已启用":"未确认回声消除，请用耳机测试插话");
                }
                mic.startRecording();
                if(mic.getRecordingState()!=AudioRecord.RECORDSTATE_RECORDING) throw new IOException("Mic denied");
            }
            if(finished) return;
            capturing=false;
            running=this;
            if (assistantMode) log("assist-full/3".equals(mode) ? "完整聆听 · 备份状态和费用请在电脑查看" : "assist-both/3".equals(mode) ?
                "后台 AI 整理和本轮长期记忆筛选已开启" : "assist-auto/3".equals(mode) ?
                "已开启日常记忆筛选 · 长期记录仅存手机" : "assist-ai/3".equals(mode) ?
                "已开启后台 AI 整理" : "日记使用本地索引");
            state=(recordMode?"电脑记录中":"收音中")+(cloud?" · 云端转写":" · 仅局域网");
            ui.post(()->{
                if(finished) return;
                notice.setContentTitle(recordMode?"个人AI秘书 · 收音并保存到电脑":"个人AI秘书 · 正在收音")
                    .setContentText(cloud?"有声片段发送到 DeepSeek":"仅局域网传输")
                    .setWhen(System.currentTimeMillis()).setUsesChronometer(true);
                try { getSystemService(NotificationManager.class).notify(80,notice.build()); }
                catch (SecurityException e) { log("通知权限已失效，停止收音"); stopSelf(); }
            });
            log("配对成功，开始采集 16 kHz 单声道");
            transport.start();
            BargeGate gate=new BargeGate();
            SpeechGate filter=new SpeechGate(transport);
            OfflineControl.Window local=new OfflineControl.Window();
            BargeGate.Sink send=(pcm,cut)->{
                int flags=cut ? 0x80000000 : (speaking ? 0x40000000 : 0);
                if(leaveRequested){
                    leaveRequested=false;
                    flags=0x20000000;
                }
                // Bits 0..19 cover 24 hours at 10 Hz. Only reply to a numbered wake.
                flags |= cueReceipt.getAndSet(0);
                int detection=voice.analyze(pcm);
                if(!speaking && !cuePlaying && !leaving && !mediaHeld && (detection&1)!=0)
                    heardUntil=SystemClock.elapsedRealtime()+650;
                if(assistantMode && !speaking && !cuePlaying && !leaving && !mediaHeld){
                    boolean soft=filter.onset(pcm);
                    if(soft){
                        detection|=1;
                        heardUntil=SystemClock.elapsedRealtime()+650;
                    }
                }
                // S14: don't let media playing on the phone trigger a local keyword wake.
                if(mediaHeld) detection=MediaGuard.apply(detection,true);
                if(device!=null && keyWake.getAndSet(false) && !inChat && !speaking && !leaving)detection|=4;
                if (!cloud || speaking || leaving || inChat) detection &= 1;
                if(assistantMode && local.feed(this,pcm,detection,reconnecting)){
                    filter.feed(new byte[3200],flags,0);
                    return;
                }
                filter.feed(pcm,flags,detection);
            };
            boolean stopping=false;
            long playbackTail=0;
            byte[] frame=new byte[3200];
            while(!finished){
                if(device!=null){
                    device.read(frame,cuePlaying);
                }else{
                    int offset=0;
                    while(offset<frame.length && !finished){
                        int n=mic.read(frame,offset,frame.length-offset,AudioRecord.READ_BLOCKING);
                        if(n<=0) throw new IOException("Capture interrupted");
                        offset+=n;
                    }
                }
                if(finished) break;
                long now=SystemClock.elapsedRealtime();
                {
                    boolean music=false;
                    try { AudioManager am=getSystemService(AudioManager.class); music=am!=null && am.isMusicActive(); }
                    catch(RuntimeException ignored) { }
                    boolean held=mediaGuard.feed(music,speaking||cuePlaying,inChat,now);
                    if(held!=mediaHeld){
                        mediaHeld=held;
                        if(held) log("检测到手机正在播放媒体，暂停本地唤醒词（按键与插话不受影响）");
                        else log("媒体已停止，恢复本地唤醒词");
                    }
                }
                inputLevel=SpeechGate.level(frame,0);
                capturing=true;
                if(now<cueUntil) WakeTone.reduceEcho(frame);
                boolean playing=device!=null ? device.playing() : ready && engine!=null && engine.isSpeaking();
                String notice=noticeId;
                if(notice!=null && (inChat || mediaHeld || !WechatNotice.locked(this)))cancelNotice(notice);
                if(notice!=null&&playing)noticePlaying(notice);
                if(privatePlayback && !playing && now>=muteUntil &&
                        (noticeId==null || device==null || !device.synthesizing())){
                    endNotice(false);
                    privatePlayback=false;
                }
                if(privatePlayback && playing) muteUntil=now+700;
                if(privatePlayback) Arrays.fill(frame,(byte)0);
                if(leaving && playing && !stopping){
                    stopping=true;
                    stopPlayback();
                    muteUntil=now+300;
                }
                if(!playing) stopping=false;
                boolean manual=bargeMode && manualCut;
                manualCut=false;
                speaking=playing && !stopping;
                if(speaking) playbackTail=now+300;
                if(bargeMode && !leaving && (speaking || manual || now<playbackTail)) {
                    if(gate.feed(frame,true,manual,send)) {
                        stopping=true;
                        speaking=false;
                        playbackTail=0;
                        muteUntil=0;
                        if(!finished) stopPlayback();
                        log(manual?"已按键打断，请继续说":"检测到插话，已停止播报");
                    } else muteUntil=0;
                } else {
                    if(playing && !stopping) muteUntil=now+500;
                    if(now<muteUntil)Arrays.fill(frame,(byte)0);
                    gate.feed(frame,false,false,send);
                }
                if(!speaking && playbackTail!=0 && now>=playbackTail) {
                    playbackTail=0;
                    log("播报结束 · 本轮未触发打断的短声累计 "+gate.rejectedCount()+" 次");
                }
            }
        }catch(AudioLink.Refused ex){
            if (!finished) problem(ex.getMessage());
        }catch(Exception | LinkageError ex){
            if(!finished) problem(device==null?"聆听中断了，请检查网络和麦克风。":device.problem());
        }finally{
            if(device!=null)device.close();
            if(echo!=null)echo.release();
            if(mic!=null)mic.release();
            if(!finished)ui.post(()->{if(!finished)stopSelf();});
        }
    }
    static void storageError() {
        Mic service=running;
        if (service!=null) service.problem("手机暂存空间不足，未能保存离线片段。");
    }

    void stopWithMessage(String message) {
        if (!finished) {problem(message); ui.post(this::stopSelf);}
    }

    void offline() {
        generation++;
        if (finished) return;
        reconnecting=true;
        inChat=thinking=leaving=leaveRequested=false;
        cueReceipt.set(0);
        ui.post(()->{
            if (finished || !reconnecting) return;
            stopPlayback();
            notice.setContentTitle("正在重新连接电脑").setContentText(recordMode?"断网期间在手机加密暂存语音":"断网期间不保存声音");
            try {getSystemService(NotificationManager.class).notify(80,notice.build());}
            catch (SecurityException e) { stopSelf(); }
        });
    }

    private final Runnable updates=new Runnable(){
        public void run() {
            if(finished) return;
            if(!reconnecting) Today.connected(Mic.this);
            ui.postDelayed(this,30000);
        }
    };

    void linked(BufferedReader input,Socket current) {
        if (finished) return;
        socket=current;
        ui.removeCallbacks(updates);
        ui.post(updates);
        sent=lastWake=0;
        previews.clear();heardUntil=0;
        reconnecting=false;
        int token=++generation;
        ui.post(()->{
            if (finished || generation!=token) return;
            notice.setContentTitle(recordMode?"正在聆听并保存到电脑":"正在聆听")
                .setContentText(cloudMode?"有声片段交给 DeepSeek 处理":"仅传给自己的电脑");
            try {getSystemService(NotificationManager.class).notify(80,notice.build());}
            catch (SecurityException e) {stopSelf();}
        });
        new Thread(()->receive(input,current,token),"receipts").start();
    }

    private void receive(BufferedReader in,Socket current,int token) {
        String session=UUID.randomUUID().toString()+":";
        int liveClip=0, finalized=0;
        try{
            while(!finished){
                String line=in.readLine();
                if(line==null || finished || generation!=token)break;
                JSONObject event=new JSONObject(line);
                if(event.has("draft") || event.has("transcribing")){
                    int id=event.optInt("clip_id",0);
                    if(id>finalized && !speaking && Assistant.visible && Assistant.unlocked(this)){
                        long now=SystemClock.elapsedRealtime();
                        if(event.has("draft") && id>=liveClip){
                            liveClip=id;
                            previews.update(session+id,event.optString("draft"),now);
                        }else if(event.has("transcribing")){
                            previews.closeClip(session+id,now);
                        }
                    }
                    continue;
                }
                if (event.has("assistant") && assistantMode) {
                    JSONObject task=event.getJSONObject("assistant");
                    boolean privateAnswer=task.optBoolean("private") || "recall".equals(task.optString("action")) || "agenda".equals(task.optString("action"));
                    Assistant.accept(this,task,true,() -> !finished && !leaving && token==generation && running==this,reply -> {
                        if (privateAnswer) {
                            if (!Assistant.unlocked(this)) return;
                            privatePlayback=true;
                        }
                        log("已处理");
                        speak(reply);
                    });
                } else if(event.has("frames")){
                    if(cloudMode && !leaving) {
                        String address=event.optString("wake_word","");
                        if(!address.isEmpty()) waiting="等待唤醒 · 说「"+address+"」";
                        inChat=event.optBoolean("chat_active");
                        thinking=event.optBoolean("chat_busy");
                        int left=event.optInt("chat_left");
                        if(speaking) conversation="正在播报 · 可以直接插话";
                        else if(cuePlaying) conversation="已唤醒 · 听完双响请说";
                        else if(thinking) conversation="正在听取或处理语音…";
                        else if(inChat && left>0) conversation=(event.optInt("chat_turns")==0 ? "已唤醒 · 请说" : "可直接追问")+" · 剩余 "+left+" 秒";
                        else conversation=waiting;
                    }
                    metrics="手机已发 "+sent+" 帧　电脑已收 "+event.getInt("frames")+" 帧\n"+
                        event.getInt("db")+" dBFS　分段 "+event.getInt("segments")+"　缺帧 "+event.getInt("lost")+
                        (cloudMode?"\n唤醒 "+event.optInt("wakes")+" 次　双响完成 "+event.optInt("chimes")+" 次":"")+
                        (recordMode?"\n电脑已加密保存 "+event.optInt("saved")+" 段":"");
                }else{
                    if(event.optBoolean("left_chat")){
                        leaving=inChat=thinking=speaking=false;
                        conversation=waiting;
                        ui.post(()->{
                            if(!finished && token==generation) stopPlayback();
                        });
                    }
                    if(event.has("spoken") || event.has("revise")) {
                        int clip=event.optInt("clip_id",-1);
                        if(clip>=0 && clip<lastWake && !recordMode) continue;
                        if(event.has("spoken")) {
                            String caption=event.optString("display",event.getString("spoken"));
                            finalized=Math.max(finalized,clip);
                            // Keep the preview until Main binds the matching stored row.
                            if(ChatText.emptySpeech(caption))previews.remove(session+clip);
                            if(recordMode)SpeakerBook.receive(this,event.optJSONObject("speaker_book"));
                            SpeechLog.refineSpeakers(this,session,clip,event.optJSONArray("speaker_updates"),recordMode);
                            SpeechLog.caption(this,caption,recordMode,clip>0?session+clip:null,event.optString("source_uid"),
                                event.getString("spoken"),event.optLong("said_at",0),
                                event.optString("speaker_display",event.optString("speaker")));
                        } else if(clip>0) {
                            SpeechLog.revise(this,session+clip,event.getString("revise"),recordMode);
                        }
                        continue;
                    }
                    String msg=event.getString("text");
                    String stage=event.optString("voice_stage");
                    if(!stage.isEmpty()) {
                        if("error".equals(stage) || "unclear".equals(stage)){
                            problem(msg,token);
                            int failedClip=event.optInt("clip_id",0);
                            if(failedClip>0)previews.remove(session+failedClip);
                        }
                        continue;
                    }
                    if(!event.has("answer") && !msg.startsWith("转写 · ")) log(msg);
                    if(event.has("wake_id")) {
                        confirmWake(event.optInt("wake_id"));
                        if(!finished && !leaving)Today.shareWake(getApplicationContext(),event.optString("voice_token"));
                    }
                    if(event.has("answer") && !leaving){
                        String reply=event.getString("answer");
                        String spoken=event.optString("brief",reply);
                        String reading=event.optString("reading");
                        if(reading.matches("[a-f0-9]{32}"))SpeechLog.reading(this,reply,recordMode,reading);
                        else SpeechLog.append(this,true,reply,recordMode);
                        ui.post(()->{
                            if (finished || leaving || token!=generation) return;
                            if(!event.optBoolean("left_chat") && Assistant.draft==null && !Assistant.sending) Assistant.clear();
                            speak(spoken);
                        });
                    }
                }
            }
        }catch(Exception ex){ /* stop below */ }
        try {current.close();} catch (IOException ignored) {}
    }
    @Override public void onDestroy(){
        finished=true;
        endNotice(true);
        generation++;
        reconnecting=false;
        AudioLink stream=link;
        if(stream!=null)new Thread(stream::close,"stop-link").start();
        if (running==this){running=null;WechatNotice.cancel();}
        speaking=manualCut=false;
        ready=false;
        ui.removeCallbacksAndMessages(null);
        Socket s=socket;
        if(s!=null)new Thread(()->{try{s.close();}catch(IOException ignored){}}).start();
        LiveHeadset live=device;
        if(live!=null)new Thread(live::close,"headset-stop").start();
        usingHeadset=false;
        if(engine!=null){engine.stop();engine.shutdown();}
        if(lock!=null && lock.isHeld()) lock.release();
        stopForeground(STOP_FOREGROUND_REMOVE);
        capturing=false;
        inputLevel=0;
        previews.clear();heardUntil=0;
        active=false;
        listeningMode="";
        SpeechLog.clearTemporary();
        state="已停止";
        log("收音已停止");
        super.onDestroy();
    }
}
