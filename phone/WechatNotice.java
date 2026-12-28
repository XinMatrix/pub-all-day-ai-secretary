package top.xinmatrix.secretarylab;

import android.app.*;
import android.content.*;
import android.os.SystemClock;
import android.service.notification.StatusBarNotification;
import java.io.*;
import java.net.Socket;
import java.nio.charset.StandardCharsets;
import java.util.*;
import java.util.concurrent.*;
import org.json.JSONObject;

/** No notification-history scan, disk queue, speaker fallback or desktop commands. */
final class WechatNotice implements Runnable {
    static volatile String status="只处理开启后收到的新通知";
    private static final ThreadPoolExecutor jobs=new ThreadPoolExecutor(0,1,20,TimeUnit.SECONDS,
        new ArrayBlockingQueue<>(5),new ThreadPoolExecutor.AbortPolicy());
    private static final Map<String,Long> seen=new LinkedHashMap<>();
    private static final Set<WechatNotice> pending=Collections.newSetFromMap(new ConcurrentHashMap<>());
    private final Context app;
    private final String key,title,text,id=UUID.randomUUID().toString().replace("-","");
    private final long start;
    private final Mic session;
    private volatile boolean cancelled;
    private volatile Socket connection;

    static void post(Context context,StatusBarNotification item,Notification n,String title,String text){
        if(!Inbox.contacts(context).contains(title) || title.isEmpty() || text.trim().isEmpty()
                || text.length()>600 || n.extras.getBoolean(Notification.EXTRA_IS_GROUP_CONVERSATION,false)
                || n.extras.getCharSequence(Notification.EXTRA_CONVERSATION_TITLE)!=null
                || (n.category!=null && !Notification.CATEGORY_MESSAGE.equals(n.category))
                || text.matches("(?s)^(?:\\[\\d+条\\]|\\d+条新消息|你收到了一条新消息|收到一条新消息).*")
                || text.matches("(?s)^[^\\s:：]{1,32}[:：]\\s+.*"))return;
        long age=System.currentTimeMillis()-item.getPostTime();
        if(age<0 || age>5000 || !locked(context))return;
        Mic session=Mic.noticeSession();
        if(session==null){status="耳麦未就绪或正在使用，已跳过";return;}
        long now=SystemClock.elapsedRealtime();
        String stamp=item.getKey()+"\n"+title+"\n"+text;
        Long last=seen.put(stamp,now);
        while(seen.size()>48)seen.remove(seen.keySet().iterator().next());
        if(last!=null && now-last<90000)return;
        WechatNotice job=new WechatNotice(context.getApplicationContext(),session,item.getKey(),title,text,now-age);
        pending.add(job);
        try{jobs.execute(job);}catch(RejectedExecutionException full){pending.remove(job);}
    }
    private WechatNotice(Context c,Mic mic,String k,String t,String body,long when){
        app=c;session=mic;key=k;title=t;text=body;start=when;
    }
    static boolean locked(Context c){
        KeyguardManager k=c.getSystemService(KeyguardManager.class);
        return k!=null && k.isKeyguardLocked();
    }
    static void cancel(){
        seen.clear();
        for(WechatNotice e:pending)e.stop();
    }
    static void remove(String key){for(WechatNotice e:pending)if(key.equals(e.key))e.stop();}
    private void stop(){
        cancelled=true;
        Socket s=connection;
        if(s!=null)new Thread(()->{try{s.close();}catch(IOException ignored){}},"wx-close").start();
        Assistant.UI.post(()->session.cancelNotice(id));
    }
    private boolean current(){
        return !cancelled && Inbox.listening && locked(app) && Inbox.authorized(app)
            && Inbox.sources(app).contains(Inbox.WECHAT) && Inbox.contacts(app).contains(title)
            && session==Mic.noticeSession() && SystemClock.elapsedRealtime()-start<60000;
    }
    static void write(OutputStream out,String value)throws IOException{
        out.write((value+"\n").getBytes(StandardCharsets.UTF_8));out.flush();
    }
    @Override public void run(){
        try{
            if(!current())return;
            status="正在核对电脑空闲状态";
            try(Socket s=Peer.connect(app,sock->connection=sock)){
                BufferedReader in=new BufferedReader(new InputStreamReader(s.getInputStream(),StandardCharsets.UTF_8));
                OutputStream out=s.getOutputStream();
                String ready=Peer.authenticate(in,out,"wechat/1");
                if(!"READY wechat/1".equals(ready)){
                    status="IDLE_REQUIRED".equals(ready)?"电脑空闲不足 10 分钟，已跳过":"电脑播报服务未就绪";
                    return;
                }
                if(!current())return;
                long age=SystemClock.elapsedRealtime()-start;
                if(age>45000)return;
                s.setSoTimeout((int)(60000-age));
                write(out,new JSONObject().put("id",id).put("age",age).put("sender",title).put("text",text).toString());
                status="正在判断是否需要播报";
                String line=in.readLine();
                if(line==null || !current()){status="已跳过本条消息";return;}
                JSONObject answer=new JSONObject(line);
                String speech=answer.getString("speech");
                if(!id.equals(answer.getString("id")) || speech.isEmpty() || speech.length()>280)return;
                write(out,"LOCKED");
                s.setSoTimeout(4500);
                if(!"PLAY".equals(in.readLine()) || !current())return;
                FutureTask<Boolean> queued=new FutureTask<>(()->current() && session.playNotice(id,"微信，"+title+"，"+speech));
                Assistant.UI.post(queued);
                boolean ok;
                try{ok=queued.get(2,TimeUnit.SECONDS);}finally{queued.cancel(false);}
                status=ok?"已交给耳麦播放":"耳麦忙，已跳过";
                write(out,ok?"QUEUED":"SKIP");
            }
        }catch(Exception ignored){status="连接中断或消息过期，未重试";}
        finally{connection=null;pending.remove(this);}
    }
}
