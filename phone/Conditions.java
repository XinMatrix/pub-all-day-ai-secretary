package top.xinmatrix.secretarylab;

import android.app.*;
import android.content.*;
import android.location.*;
import android.os.*;
import java.util.*;
import org.json.*;

/** Explicit, time-limited local conditions. Coordinates and senders are encrypted in NoteStore. */
public final class Conditions extends Service implements LocationListener {
    static String resolve(Context c,String requested){
        if(!Inbox.authorized(c))return null;
        String found=null;
        for(String app:Inbox.sources(c)){
            try{
                String label=c.getPackageManager().getApplicationLabel(c.getPackageManager().getApplicationInfo(app,0)).toString();
                if(!requested.isEmpty() && !requested.equals(label) && !requested.equals(app))continue;
                if(found!=null)return null;
                found=app;
            }catch(Exception missing){}
        }
        return found;
    }
    static void message(Context c,String app,String title,long at){
        if(!Inbox.authorized(c) || !Inbox.sources(c).contains(app))return;
        try{
            if(!any(c,"waiting."))return;
            observe(c,new NoteStore(c).identified(),app,title,at);
        }catch(Exception unavailable){ /* Keep the deadline. */ }
    }
    static boolean any(Context c,String prefix){
        for(String k:FollowUp.prefs(c).getAll().keySet())if(k.startsWith(prefix))return true;
        return false;
    }
    static void observe(Context c,JSONArray notes,String app,String title,long at)throws JSONException{
        synchronized(Reminder.class){
            for(int i=0;i<notes.length();i++){
                JSONObject row=notes.getJSONObject(i);
                String id=row.getString("id");
                if(!FollowUp.prefs(c).getBoolean("waiting."+id,false) || !app.equals(row.optString("waitApp"))
                        || !title.trim().equals(row.optString("waitFor")) || at<=row.optLong("confirmed")
                        || at>=Reminder.when(c,id) || Reminder.active(c,id)!=0)continue;
                Reminder.cancel(c,id);
                FollowUp.state(c,id,"reply");
            }
        }
    }
    static String place(Context c,JSONObject task)throws Exception{
        if(!Assistant.visible || !Assistant.unlocked(c) || task.optBoolean("ambient"))return "请在解锁的秘书首页设置地点。";
        if(!DeviceData.precise(c) || !DeviceData.available(c))return "请允许精确位置并打开定位，尚未保存。";
        NoteStore book=new NoteStore(c);
        JSONArray all=book.identified();
        if(all.length()>=NoteStore.LIMIT)return "记忆已满，请先整理。";
        String name=task.getString("place").trim();
        JSONObject pin=null;
        for(int i=0;i<all.length();i++){
            JSONObject r=all.getJSONObject(i);
            if(name.equals(r.optString("pin")))pin=r;
        }
        if("save_place".equals(task.getString("action"))){
            if(pin!=null)return "已有同名地点，请先删除原记录或另起名称。";
            Location fix=DeviceData.fix(c,()->Assistant.visible);
            if(fix==null || fix.getAccuracy()>80 || !Assistant.visible || !Assistant.unlocked(c))return "定位精度不足，未保存。";
            save(c,name,fix);
            return "地点已保存在手机。";
        }
        if(pin==null)return "还不知道这个地点。到那里后请先让我保存当前位置。";
        if(!Preflight.notifications(c,"remind") || !Reminder.allowed(c))return "需要通知和精准提醒权限，未设置。";
        String id=watch(c,pin,task.getString("text"),task.getInt("seconds"));
        if(id==null)return "已有相同到达提醒。";
        if(!resume(c)){
            Reminder.cancel(c,id);return "系统没有允许位置服务，未开启到达提醒。";
        }
        return "从外面进入附近时提醒一次。正在手机本地定位，有效期"+task.getInt("seconds")/60+"分钟。";
    }
    static JSONObject row(String id,String text)throws JSONException{
        return new JSONObject().put("id",id).put("source","reminder").put("text",text).put("revision",1)
            .put("confirmed",System.currentTimeMillis());
    }
    static JSONObject save(Context c,String name,Location loc)throws Exception{
        NoteStore book=new NoteStore(c);
        JSONObject pin=row(NoteStore.newId(),"地点 · "+name).put("pin",name)
            .put("latitude",loc.getLatitude()).put("longitude",loc.getLongitude());
        book.save(book.identified().put(pin));
        return pin;
    }
    static String watch(Context c,JSONObject pin,String text,int seconds)throws Exception{
        NoteStore book=new NoteStore(c);JSONArray all=book.identified();
        String ref=pin.getString("id"),id=NoteStore.newId();
        for(int i=0;i<all.length();i++){
            JSONObject item=all.getJSONObject(i);
            if(ref.equals(item.optString("arrival")) && text.equals(item.optString("text"))
                    && "watch".equals(FollowUp.state(c,item.getString("id"))))return null;
        }
        book.save(all.put(row(id,text).put("arrival",ref)));
        FollowUp.prefs(c).edit().putLong("watch."+id,System.currentTimeMillis()+1000L*seconds).commit();
        FollowUp.state(c,id,"watch");
        return id;
    }
    static boolean resume(Context context){
        Context c=context.getApplicationContext();
        if(!any(c,"watch.") || !DeviceData.precise(c))return false;
        try{c.startForegroundService(new Intent(c,Conditions.class));return true;}
        catch(RuntimeException denied){return false;}
    }
    static void visit(Context c,Location point)throws Exception{
        SharedPreferences prefs=FollowUp.prefs(c);
        JSONArray all=new NoteStore(c).identified();
        Map<String,JSONObject> rows=new HashMap<>();
        for(int i=0;i<all.length();i++)rows.put(all.getJSONObject(i).getString("id"),all.getJSONObject(i));
        synchronized(Reminder.class){
            for(String k:prefs.getAll().keySet()){
                if(!k.startsWith("watch."))continue;
                String id=k.substring(6);
                JSONObject r=rows.get(id),pin=r==null?null:rows.get(r.optString("arrival"));
                if(pin==null || prefs.getLong(k,0)<=System.currentTimeMillis() || !"watch".equals(FollowUp.state(c,id))){
                    Reminder.cancel(c,id);continue;
                }
                if(point==null || !DeviceData.recent(point) || point.getAccuracy()>80)continue;
                float[] distance=new float[1];
                Location.distanceBetween(point.getLatitude(),point.getLongitude(),pin.getDouble("latitude"),pin.getDouble("longitude"),distance);
                if(distance[0]-point.getAccuracy()>250)prefs.edit().putBoolean("outside."+id,true).commit();
                if(distance[0]+point.getAccuracy()<=200 && prefs.getBoolean("outside."+id,false)){
                    Reminder.schedule(c,id,System.currentTimeMillis()+5000,"","normal");
                    FollowUp.state(c,id,"scheduled");
                    prefs.edit().remove(k).remove("outside."+id).commit();
                }
            }
        }
    }
    private final Handler timer=new Handler(Looper.getMainLooper());
    private final Runnable tick=new Runnable(){
        public void run(){check(null);timer.postDelayed(this,60000);}
    };
    private void check(Location p){
        NoteStore.IO.execute(()->{
            try{visit(this,p);}catch(Exception ignored){}
            if(!any(this,"watch.") || !DeviceData.precise(this))stopSelf();
        });
    }
    @Override public int onStartCommand(Intent intent,int flags,int startId){
        NotificationManager nm=getSystemService(NotificationManager.class);
        nm.createNotificationChannel(new NotificationChannel("arrival","位置提醒",NotificationManager.IMPORTANCE_LOW));
        PendingIntent end=PendingIntent.getService(this,85,new Intent(this,Conditions.class).setAction("stop"),PendingIntent.FLAG_IMMUTABLE);
        startForeground(853,new Notification.Builder(this,"arrival").setSmallIcon(android.R.drawable.ic_menu_mylocation)
            .setContentTitle("到达提醒 · 正在本机定位").setLocalOnly(true).setOngoing(true)
            .addAction(new Notification.Action.Builder(null,"停止全部到达提醒",end).build()).build());
        if(intent!=null && "stop".equals(intent.getAction())){
            synchronized(Reminder.class){
                for(String k:FollowUp.prefs(this).getAll().keySet())if(k.startsWith("watch."))Reminder.cancel(this,k.substring(6));
            }
            stopSelf();return START_NOT_STICKY;
        }
        LocationManager lm=getSystemService(LocationManager.class);
        try{
            boolean listening=false;
            for(String p:new String[]{"network","gps"})if(lm.isProviderEnabled(p)){
                lm.requestLocationUpdates(p,20000,15,this);listening=true;
            }
            if(!listening){stopSelf();return START_NOT_STICKY;}
            timer.removeCallbacks(tick);timer.post(tick);
        }catch(RuntimeException denied){stopSelf();return START_NOT_STICKY;}
        return START_STICKY;
    }
    public void onLocationChanged(Location p){check(p);}
    public void onProviderDisabled(String p){}
    public void onProviderEnabled(String p){}
    public void onStatusChanged(String p,int status,Bundle b){}
    public IBinder onBind(Intent i){return null;}
    public void onDestroy(){
        timer.removeCallbacks(tick);
        try{getSystemService(LocationManager.class).removeUpdates(this);}catch(RuntimeException ignored){}
        super.onDestroy();
    }
}
