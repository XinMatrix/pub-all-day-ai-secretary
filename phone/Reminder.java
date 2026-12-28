package top.xinmatrix.secretarylab;

import android.app.*;
import android.content.*;
import android.net.Uri;
import android.os.*;
import android.media.*;
import org.json.*;
import android.provider.Settings;
import android.widget.Toast;
import java.util.*;

public class Reminder extends BroadcastReceiver {
    private static PendingIntent alarm(Context c,String id) {
        Intent i=new Intent(c,Reminder.class).setData(Uri.parse("secretary:note/"+id)).putExtra("id",id);
        return PendingIntent.getBroadcast(c,0,i,PendingIntent.FLAG_IMMUTABLE);
    }


    private static SharedPreferences prefs(Context c){return c.getSharedPreferences("alarms",0);}
    static long when(Context c,String id){return prefs(c).getLong(id,0);}
    static String rule(Context c,String id){return prefs(c).getString("repeat."+id,"");}
    static String level(Context c,String id){return prefs(c).getString("level."+id,"normal");}
    static String label(String level){
        return "alarm".equals(level)?"强制闹钟":"important".equals(level)?"重要提醒":"普通提醒";
    }
    static long active(Context c,String id){return prefs(c).getLong("active."+id,0);}
    static boolean hasActive(Context c){
        for(String k:prefs(c).getAll().keySet())if(k.startsWith("active."))return true;
        return false;
    }
    static boolean precise(Context c){
        return Build.VERSION.SDK_INT<31 || c.getSystemService(AlarmManager.class).canScheduleExactAlarms();
    }
    private static Intent settings(Context c){
        return new Intent(Settings.ACTION_REQUEST_SCHEDULE_EXACT_ALARM,Uri.parse("package:"+c.getPackageName()));
    }
    static boolean allowed(Context c){
        if(precise(c))return true;
        NotificationManager nm=c.getSystemService(NotificationManager.class);
        nm.createNotificationChannel(new NotificationChannel("remind","提醒",NotificationManager.IMPORTANCE_DEFAULT));
        nm.notify(851,new Notification.Builder(c,"remind").setSmallIcon(android.R.drawable.ic_lock_idle_alarm)
                .setContentTitle("请允许闹钟和提醒").setContentText("点击授权，返回后重新设置新提醒")
                .setContentIntent(PendingIntent.getActivity(c,851,settings(c),PendingIntent.FLAG_IMMUTABLE))
                .setAutoCancel(true).setLocalOnly(true).build());
        return false;
    }
    private static PendingIntent open(Context c,String id){
        return PendingIntent.getActivity(c,0,new Intent(c,Notes.class)
            .setData(Uri.parse("secretary:note/"+id)).putExtra("focus",id),PendingIntent.FLAG_IMMUTABLE);
    }
    // A repeat and a follow-up can coexist. Only the earlier needs an OS timer.
    private static void arm(Context c,String id,boolean restoring){
        AlarmManager am=c.getSystemService(AlarmManager.class);
        long at=when(c,id),retry=prefs(c).getLong("retry."+id,0);
        if(retry>0 && (at==0 || retry<at))at=retry;
        if(at==0){am.cancel(alarm(c,id));return;}
        if(restoring && !allowed(c)){
            am.setAndAllowWhileIdle(AlarmManager.RTC_WAKEUP,at,alarm(c,id));
        }else if("alarm".equals(level(c,id))){
            am.setAlarmClock(new AlarmManager.AlarmClockInfo(at,open(c,id)),alarm(c,id));
        }else am.setExactAndAllowWhileIdle(AlarmManager.RTC_WAKEUP,at,alarm(c,id));
    }

    static synchronized void cancel(Context c,String id){
        FollowUp.prefs(c).edit().remove("waiting."+id).remove("watch."+id).commit();
        FollowUp.state(c,id,"cancel");
        prefs(c).edit().remove(id).remove("repeat."+id).remove("level."+id)
            .remove("base."+id).remove("active."+id).remove("retry."+id).remove("count."+id).commit();
        arm(c,id,false);
        silence(c,id);
    }
    private static void silence(Context c,String id){
        c.getSystemService(NotificationManager.class).cancel(id,80);
        if(!ringing(c)) c.stopService(new Intent(c,Ring.class));
    }

    static void schedule(Context c,String id,long at){schedule(c,id,at,"");}
    static void schedule(Context c,String id,long at,String repeat){schedule(c,id,at,repeat,level(c,id));}
    static synchronized void schedule(Context c,String id,long at,String repeat,String level){
        if(at<=System.currentTimeMillis() || !Preflight.notifications(c,"remind") || !allowed(c)
                || !level.matches("normal|important|alarm"))throw new IllegalStateException("Cannot schedule");
        replace(c,id,at,repeat,level,at);
    }
    private static final String[] KEYS={"","repeat.","level.","active.","retry.","count.","base."};
    private static void replace(Context c,String id,long at,String repeat,String level,long base){
        SharedPreferences p=prefs(c);
        Map<String,?> old=p.getAll();
        try{
            if(!p.edit().putLong(id,at).putString("repeat."+id,repeat).putString("level."+id,level)
                    .putString("zone."+id,java.time.ZoneId.systemDefault().getId())
                    .putLong("base."+id,base).remove("active."+id).remove("retry."+id).remove("count."+id).commit())
                throw new IllegalStateException("Status unavailable");
            arm(c,id,false);
        }catch(RuntimeException failure){
            SharedPreferences.Editor edit=p.edit();
            for(String prefix:KEYS){
                String key=prefix+id;
                Object value=old.get(key);
                if(value instanceof Long)edit.putLong(key,(Long)value);
                else if(value instanceof String)edit.putString(key,(String)value);
                else edit.remove(key);
            }
            edit.commit();
            arm(c,id,true);
            throw failure;
        }
        silence(c,id);
    }
    static synchronized void restore(Context c){
        if(precise(c))c.getSystemService(NotificationManager.class).cancel(851);
        for(String id:prefs(c).getAll().keySet()){
            if(!id.matches("[0-9a-f]{32}"))continue;
            try{deliver(c,id,true);}catch(RuntimeException ignored){}
        }
        Agenda.refresh(c);
    }

    static synchronized String control(Context c,JSONObject task)throws Exception{
        String op=task.getString("op"), target=Recall.key(task.optString("target"));
        long now=System.currentTimeMillis(), requested=task.getLong("requested");
        if(task.optBoolean("ambient") || !op.matches("ack|snooze|cancel") || Math.abs(now-requested)>120000 ||
                (task.has("target") && target.isEmpty()))return "指令过期或不明确，未更改提醒。";
        String match=null;
        JSONArray notes=new NoteStore(c).identified();
        for(int i=0;i<notes.length();i++){
            JSONObject item=notes.getJSONObject(i);
            String id=item.getString("id");
            long fired=active(c,id);
            boolean named=!target.isEmpty();
            if(named && !Recall.key(item.getString("text")).contains(target))continue;
            if(fired>requested+1500)continue;
            boolean current=fired>0 && (named || "alarm".equals(level(c,id)) || now-fired<=600000);
            if(!current && !(named && op.equals("cancel") && (when(c,id)>now || "watch".equals(FollowUp.state(c,id)))))continue;
            if(match!=null)return "有多条符合，请说清具体事项，暂时都没改。";
            match=id;
        }
        if(match==null)return "没找到对应的提醒，未作更改。";
        if(op.equals("cancel")){
            cancel(c,match);
            return "已取消这条提醒，包括后续重复。";
        }
        long at=0;
        if(op.equals("snooze")){
            long seconds=task.optLong("seconds",-1);
            if(task.has("at")==task.has("seconds") || (task.has("seconds") && (seconds<1 || seconds>604800)))
                return "请明确推迟多久。";
            at=task.has("at")?task.getLong("at"):now+seconds*1000;
        }
        return respond(c,match,active(c,match),at,task.optLong("seconds",0));
    }

    static synchronized String respond(Context c,String id,long fired,long at){
        return respond(c,id,fired,at,0);
    }

    private static synchronized String respond(Context c,String id,long fired,long at,long interval){
        if(fired<=0 || fired!=active(c,id))return "这次提醒已处理。";
        long next=when(c,id),now=System.currentTimeMillis();
        if(at!=0){
            if(at<=now || at-now>604800000L || (next>0 && at>=next))
                return "请指定未来七天内、下次重复之前的时间。原提醒仍有效。";
            if(!Preflight.notifications(c,"remind") || !allowed(c))return "请检查通知和闹钟权限，原提醒仍有效。";
            replace(c,id,at,rule(c,id),level(c,id),prefs(c).getLong("base."+id,fired));
            FollowUp.state(c,id,"snoozed");
            return "好的，"+ChatText.when(at,now,interval,"")+"再提醒你。";
        }
        if(next==0){
            prefs(c).edit().remove(id).remove("active."+id).remove("retry."+id).remove("count."+id).commit();
            arm(c,id,true);
            silence(c,id);
        }
        else{
            prefs(c).edit().remove("active."+id).remove("retry."+id).remove("count."+id).commit();
            silence(c,id);
            arm(c,id,true);
        }
        FollowUp.state(c,id,"ack");
        return next==0?"已确认收到，事项仍待完成。":"已确认本次，后续仍按原时间提醒。";
    }
    static void choose(Activity c,String id,Runnable refresh) {
        if (Build.VERSION.SDK_INT>=33 && !Preflight.granted(c,android.Manifest.permission.POST_NOTIFICATIONS)) {
            c.requestPermissions(new String[]{android.Manifest.permission.POST_NOTIFICATIONS},71);
            Toast.makeText(c,"授权通知后请再点提醒",Toast.LENGTH_LONG).show();
            return;
        }
        if (!Preflight.notifications(c,"remind")) {
            c.startActivity(new Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS)
                .putExtra(Settings.EXTRA_APP_PACKAGE,c.getPackageName()));
            return;
        }
        if(!precise(c)){c.startActivity(settings(c));return;}
        Calendar t=Calendar.getInstance();
        t.set(Calendar.SECOND,0);
        t.set(Calendar.MILLISECOND,0);
        new DatePickerDialog(c,(v,y,m,d) -> {
            t.set(y,m,d);
            new TimePickerDialog(c,(clock,h,min) -> {
                t.set(Calendar.HOUR_OF_DAY,h);
                t.set(Calendar.MINUTE,min);
                long at=t.getTimeInMillis();
                if (at<=System.currentTimeMillis()) {
                    Toast.makeText(c,"请选择未来的时间",Toast.LENGTH_LONG).show();
                    return;
                }
                try {
                    schedule(c,id,at);
                    refresh.run();
                } catch (RuntimeException e) {
                    Toast.makeText(c,"系统未允许提醒",Toast.LENGTH_LONG).show();
                }
            },t.get(Calendar.HOUR_OF_DAY),t.get(Calendar.MINUTE),true).show();
        },t.get(Calendar.YEAR),t.get(Calendar.MONTH),t.get(Calendar.DAY_OF_MONTH)).show();
    }


    @Override public void onReceive(Context c,Intent i){
        PendingResult pending=goAsync();
        NoteStore.IO.execute(()->{
            try{
                String action=i.getAction(),id=i.getStringExtra("id");
                if(Agenda.REFRESH.equals(action))Agenda.refresh(c);
                else if(Intent.ACTION_TIMEZONE_CHANGED.equals(action)){moveZone(c);restore(c);}
                else if(Intent.ACTION_BOOT_COMPLETED.equals(action) || Intent.ACTION_MY_PACKAGE_REPLACED.equals(action)
                        || AlarmManager.ACTION_SCHEDULE_EXACT_ALARM_PERMISSION_STATE_CHANGED.equals(action))restore(c);
                else if(id!=null && id.matches("[0-9a-f]{32}")){
                    if(action==null)deliver(c,id,false);
                    else if("ack".equals(action) || "later".equals(action)){
                        String result=respond(c,id,i.getLongExtra("time",0),
                            "later".equals(action)?System.currentTimeMillis()+600000:0);
                        Assistant.UI.post(()->Toast.makeText(c,result,Toast.LENGTH_SHORT).show());
                    }
                }
            }catch(RuntimeException failure){
                Assistant.UI.post(()->Toast.makeText(c,"提醒操作未完成，请检查系统权限",Toast.LENGTH_LONG).show());
            }finally{pending.finish();}
        });
    }

    private static synchronized void moveZone(Context c){
        SharedPreferences p=prefs(c);
        for(String id:p.getAll().keySet()){
            if(!id.matches("[0-9a-f]{32}") || when(c,id)<=0 || rule(c,id).isEmpty())continue;
            String rule=rule(c,id);
            if(rule.contains("|") && !rule.contains("|local|"))continue;
            java.time.ZoneId zone=java.time.ZoneId.systemDefault();
            java.time.ZoneId old=java.time.ZoneId.of(p.getString("zone."+id,zone.getId()));
            if(old.equals(zone))continue;
            long base=p.getLong("base."+id,when(c,id));
            long local=java.time.Instant.ofEpochMilli(base).atZone(old).withZoneSameLocal(zone).toInstant().toEpochMilli();
            long next=Schedule.next(local,System.currentTimeMillis(),rule);
            p.edit().putLong(id,next).putLong("base."+id,local).putString("zone."+id,zone.getId()).commit();
        }
    }
    private static PendingIntent button(Context c,String id,long time,String op){
        Intent i=new Intent(c,Reminder.class).setAction(op).setData(Uri.parse("secretary:"+id+"/"+time+"/"+op))
            .putExtra("id",id).putExtra("time",time);
        return PendingIntent.getBroadcast(c,0,i,PendingIntent.FLAG_IMMUTABLE);
    }
    private static Notification notice(Context c,String id,long time,String level){
        NotificationManager nm=c.getSystemService(NotificationManager.class);
        nm.createNotificationChannel(new NotificationChannel("remind","提醒",NotificationManager.IMPORTANCE_DEFAULT));
        return new Notification.Builder(c,"remind").setSmallIcon(android.R.drawable.ic_lock_idle_alarm)
            .setContentTitle("个人AI秘书 · "+label(level)).setContentText("你有一件事到时间了，点开查看")
            .setLocalOnly(true).setOngoing("alarm".equals(level)).setAutoCancel("normal".equals(level))
            .setVisibility(Notification.VISIBILITY_PRIVATE).setContentIntent(open(c,id))
            .addAction(new Notification.Action.Builder(null,"确认本次",button(c,id,time,"ack")).build())
            .addAction(new Notification.Action.Builder(null,"手机离线语音",OfflineControl.open(c,id,time)).build())
            .addAction(new Notification.Action.Builder(null,"推迟十分钟",button(c,id,time,"later")).build()).build();
    }
    private static synchronized void deliver(Context c,String id,boolean restoring){
        SharedPreferences p=prefs(c);
        long now=System.currentTimeMillis(), at=when(c,id), retry=p.getLong("retry."+id,0);
        String level=level(c,id);
        boolean strong="alarm".equals(level), important="important".equals(level);
        boolean due=at>0 && at<=now, again=retry>0 && retry<=now;
        if(due){
            FollowUp.prefs(c).edit().remove("waiting."+id).commit();
            FollowUp.state(c,id,"due");
            long base=p.getLong("base."+id,at);
            long next=Schedule.next(base,now,rule(c,id));
            // A snooze changes this occurrence only. Anchor the next one to the original local clock.
            p.edit().putLong(id,next).putLong("base."+id,base).putLong("active."+id,at)
                .remove("retry."+id).remove("count."+id).commit();

        }
        long fired=active(c,id);
        if(fired<=0){arm(c,id,true);return;}
        if(now-fired>86400000L && (!strong || restoring && !Ring.live)){
            respond(c,id,fired,0);
            FollowUp.state(c,id,"missed");
            return;
        }
        if(!due && !again && !(restoring && strong && !Ring.live)){
            arm(c,id,true);return;
        }
        long count=due?0:p.getLong("count."+id,0)+1;
        p.edit().putLong("count."+id,count).putLong("retry."+id,important && count<2?now+120000L:0).commit();
        try{arm(c,id,true);}catch(RuntimeException failed){allowed(c);}
        if(Preflight.notifications(c,"remind"))
            c.getSystemService(NotificationManager.class).notify(id,80,notice(c,id,fired,level));
        if(strong){
            try{c.startForegroundService(new Intent(c,Ring.class));}
            catch(RuntimeException restricted){
                Assistant.UI.post(()->Toast.makeText(c,"系统限制了持续响铃，请查看提醒",Toast.LENGTH_LONG).show());
            }
        }
        try{
            JSONArray notes=new NoteStore(c).identified();
            for(int i=0;i<notes.length();i++){
                JSONObject item=notes.getJSONObject(i);
                if(id.equals(item.getString("id"))){
                    Mic.announceReminder(id,fired,level,item.getString("text"));
                    break;
                }
            }
        }catch(Exception unavailable){ /* The generic notification remains usable. */ }
    }

    private static boolean ringing(Context c){
        for(String key:prefs(c).getAll().keySet()){
            if(key.startsWith("active.") && "alarm".equals(level(c,key.substring(7))))return true;
        }
        return false;
    }
    /** One audio stream even when two independent alarms overlap. */
    public static final class Ring extends Service {
        static volatile boolean live;
        private MediaPlayer player;
        private Vibrator vibrator;
        @Override public IBinder onBind(Intent i){return null;}
        @Override public int onStartCommand(Intent intent,int flags,int startId){
            NotificationManager nm=getSystemService(NotificationManager.class);
            nm.createNotificationChannel(new NotificationChannel("ring","持续响铃",NotificationManager.IMPORTANCE_LOW));
            startForeground(852,new Notification.Builder(this,"ring").setSmallIcon(android.R.drawable.ic_lock_idle_alarm)
                .setContentTitle("个人AI秘书 · 闹钟响铃中").setContentText("请用语音或提醒通知确认、推迟")
                .setContentIntent(PendingIntent.getActivity(this,852,new Intent(this,Notes.class),PendingIntent.FLAG_IMMUTABLE))
                .setLocalOnly(true).setOngoing(true).build());
            if(!ringing(this)){stopSelf();return START_NOT_STICKY;}
            if(live)return START_STICKY;
            live=true;
            AudioAttributes attrs=new AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_ALARM)
                .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION).build();
            try{
                vibrator=getSystemService(Vibrator.class);
                vibrator.vibrate(VibrationEffect.createWaveform(new long[]{0,500,800},0),attrs);
            }catch(RuntimeException ignored){}
            for(int type:new int[]{RingtoneManager.TYPE_ALARM,RingtoneManager.TYPE_RINGTONE}){
                try{
                    player=new MediaPlayer();
                    player.setAudioAttributes(attrs);
                    player.setWakeMode(this,PowerManager.PARTIAL_WAKE_LOCK);
                    player.setDataSource(this,RingtoneManager.getDefaultUri(type));
                    player.setLooping(true);
                    player.prepare();
                    player.start();
                    break;
                }catch(Exception unavailable){
                    if(player!=null)player.release();
                    player=null;
                }
            }
            if(player==null)Toast.makeText(this,"无法播放铃声，请检查系统闹钟声音",Toast.LENGTH_LONG).show();
            return START_STICKY;
        }
        @Override public void onDestroy(){
            live=false;
            if(player!=null)player.release();
            if(vibrator!=null)vibrator.cancel();
            super.onDestroy();
        }
    }
}
