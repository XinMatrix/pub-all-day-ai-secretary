package top.xinmatrix.secretarylab;

import android.content.*;
import org.json.*;
import java.util.*;
import java.io.*;
import java.util.concurrent.*;
import java.util.concurrent.atomic.AtomicBoolean;
import javax.net.ssl.SSLSocket;

/** Store opaque identifiers, dates and states here. The title stays in NoteStore. */
final class FollowUp {
    static SharedPreferences prefs(Context c){return c.getSharedPreferences("follow-up",0);}
    static String state(Context c,String id){return prefs(c).getString("state."+id,"");}
    static boolean pending(Context c,String id){
        String s=state(c,id);
        return s.equals("ack") || s.equals("due");
    }
    static void state(Context c,String id,String value){
        SharedPreferences.Editor e=prefs(c).edit().putString("state."+id,value)
            .putLong("updated."+id,System.currentTimeMillis());
        if(value.equals("cancel") || value.equals("done")){
            e.remove("series."+id).remove("version."+id).remove("lead."+id);
        }
        e.commit();
    }
    static String label(String state){
        switch(state){
            case "done":return "已完成";
            case "ack":return "已确认收到，事情还没办完";
            case "due":return "已到点，等待确认";
            case "cancel":return "已取消";
            case "reply":return "已观察到对方的新消息，已停止催促";
            case "watch":return "等待到达";
            case "missed":return "已错过，尚未确认";
            case "snoozed":return "已推迟，尚未完成";
            default:return "尚未完成";
        }
    }
    static void attach(Context c,String id,JSONObject t)throws Exception{
        SharedPreferences.Editor e=prefs(c).edit();
        if(t.has("series")){
            e.putString("series."+id,t.getString("series")).putInt("version."+id,t.getInt("version"))
                .putLong("lead."+id,t.getLong("lead"));
            if(t.has("route"))e.putString("route."+id,t.getString("route")).putLong("prep."+id,t.getLong("prep"))
                .putLong("travel."+id,t.getLong("travel"));
        }
        e.putString("state."+id,"scheduled").putLong("updated."+id,System.currentTimeMillis());
        if(!e.commit())throw new IOException();
    }
    static String update(Context c,JSONArray changes){
        int moved=0,removed=0,failed=0;
        SharedPreferences p=prefs(c);
        synchronized(Reminder.class){
            for(Map.Entry<String,?> pair:p.getAll().entrySet()){
                if(!pair.getKey().startsWith("series."))continue;
                String id=pair.getKey().substring(7);
                for(int i=0;i<changes.length();i++){
                    JSONObject rev=changes.optJSONObject(i);
                    if(rev==null || !pair.getValue().equals(rev.optString("series")) ||
                        rev.optInt("version")<p.getInt("version."+id,0))continue;
                    boolean same=rev.optInt("version")==p.getInt("version."+id,0);
                    long lead=p.getLong("lead."+id,0);
                    long eta=rev.optLong("traffic",0);
                    if(eta>0 && eta<=86400 && rev.optString("route").equals(p.getString("route."+id,"-")))
                        lead=p.getLong("prep."+id,0)+Math.max(eta,p.getLong("travel."+id,0));
                    if(same && (lead<=p.getLong("lead."+id,0) || Reminder.active(c,id)>0 ||
                            Reminder.when(c,id)<=0 || !"scheduled".equals(state(c,id))))continue;
                    long event=rev.optLong("event",-1);
                    if(event==0){Reminder.cancel(c,id);removed++;break;}
                    long now=System.currentTimeMillis();
                    if(event<0)continue;
                    if(event<=now){Reminder.cancel(c,id);removed++;break;}
                    long at=Math.max(now+5000,event-1000*lead);
                    if(same && at>=Reminder.when(c,id))continue;
                    try{
                        Reminder.schedule(c,id,at,"",Reminder.level(c,id));
                        p.edit().putInt("version."+id,rev.optInt("version")).putString("state."+id,"scheduled")
                            .putLong("lead."+id,lead).commit();
                        moved++;
                    }catch(RuntimeException unavailable){failed++;}
                }
            }
        }
        return (moved>0?"关联提醒已改期 "+moved+" 条。":"")+(removed>0?"已撤销 "+removed+" 条旧提醒。":"")
            +(failed>0?"有提醒未同步，请核对权限和原时间。":"");
    }
    static String task(Context c,JSONObject t)throws Exception{
        String op=t.getString("op"),target=Recall.key(t.optString("target"));
        long now=System.currentTimeMillis();
        if(t.optBoolean("ambient") || !op.matches("done|status") || Math.abs(t.getLong("requested")-now)>120000
                || t.has("target") && target.isEmpty())return "未能确认要处理的事项。";
        JSONArray notes=new NoteStore(c).identified();
        synchronized(Reminder.class){
            String match=null;
            for(int i=0;i<notes.length();i++){
                JSONObject item=notes.getJSONObject(i);
                String id=item.getString("id"),s=state(c,id);
                if(s.isEmpty() || s.equals("cancel") || op.equals("done") && (s.equals("done") || s.equals("reply")))continue;
                if(!target.isEmpty()){
                    if(!Recall.key(item.getString("text")).contains(target))continue;
                }else if(!pending(c,id) || (Reminder.active(c,id)==0 &&
                         now-prefs(c).getLong("updated."+id,0)>600000))continue;
                if(match!=null)return "有多条相近事项，请补充名称。";
                match=id;
            }
            if(match==null)return "没有找到可核对的事项。";
            if(op.equals("status"))return label(state(c,match))+"。";
            return finish(c,match);
        }
    }
    static String finish(Context c,String id){
        synchronized(Reminder.class){
            if(!Reminder.rule(c,id).isEmpty()){
                if(!pending(c,id))return "还没有待完成的这一次提醒。";
                if(Reminder.active(c,id)>0)Reminder.respond(c,id,Reminder.active(c,id),0);
            }else Reminder.cancel(c,id);
            state(c,id,"done");
            return "本次已标记完成。";
        }
    }
    private static final AtomicBoolean busy=new AtomicBoolean();
    private static final ExecutorService network=Executors.newSingleThreadExecutor();
    static void sync(Context context){
        Context c=context.getApplicationContext();
        if(!busy.compareAndSet(false,true))return;
        network.execute(()->{
            try{
                Map<String,String> unique=new HashMap<>();
                for(Map.Entry<String,?> pair:prefs(c).getAll().entrySet())
                    if(pair.getKey().startsWith("series."))unique.put((String)pair.getValue(),
                        prefs(c).getString("route."+pair.getKey().substring(7),""));
                List<String> ids=new ArrayList<>(unique.keySet());
                for(int i=0;i<ids.size();i+=48){
                    JSONObject batch=new JSONObject();
                    for(String key:ids.subList(i,Math.min(ids.size(),i+48)))batch.put(key,unique.get(key));
                    try(SSLSocket socket=Peer.connect(c,x->{})){
                        socket.setSoTimeout(9000);
                        BufferedReader in=new BufferedReader(new InputStreamReader(socket.getInputStream(),"UTF-8"));
                        OutputStream out=socket.getOutputStream();
                        if(!"READY alarm-revisions/1".equals(Peer.authenticate(in,out,"alarm-revisions/1")))return;
                        out.write((batch+"\n").getBytes("UTF-8"));out.flush();
                        JSONArray rows=new JSONArray(in.readLine());
                        NoteStore.IO.execute(()->update(c,rows));
                    }
                }
            }catch(Exception offline){ /* Keep original alarm until a verified update. */ }
            finally{busy.set(false);}
        });
    }
}
