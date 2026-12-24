package top.xinmatrix.secretarylab;

import android.app.*;
import android.content.*;
import android.net.Uri;
import android.os.Build;
import android.provider.Settings;
import android.widget.Toast;
import java.util.*;

public class Reminder extends BroadcastReceiver {
    private static PendingIntent alarm(Context c,String id) {
        Intent i=new Intent(c,Reminder.class).setData(Uri.parse("secretary:note/"+id)).putExtra("id",id);
        return PendingIntent.getBroadcast(c,0,i,PendingIntent.FLAG_IMMUTABLE);
    }

    static void cancel(Context c,String id) {
        c.getSystemService(AlarmManager.class).cancel(alarm(c,id));
        c.getSystemService(NotificationManager.class).cancel(id,80);
        c.getSharedPreferences("alarms",0).edit().remove(id).remove("repeat."+id).apply();
    }

    static long when(Context c,String id) {
        return c.getSharedPreferences("alarms",0).getLong(id,0);
    }

    static String rule(Context c,String id) {
        return c.getSharedPreferences("alarms",0).getString("repeat."+id,"");
    }

    private static void arm(Context c,String id,long at) {
        c.getSystemService(AlarmManager.class).setAndAllowWhileIdle(
            AlarmManager.RTC_WAKEUP,at,alarm(c,id));
    }

    static void schedule(Context c,String id,long at) {schedule(c,id,at,"");}

    static void schedule(Context c,String id,long at,String repeat) {
        if (at<=System.currentTimeMillis() || !Preflight.notifications(c,"remind"))
            throw new IllegalStateException("Cannot schedule");
        SharedPreferences saved=c.getSharedPreferences("alarms",0);
        if (!saved.edit().putLong(id,at).putString("repeat."+id,repeat).commit())
            throw new IllegalStateException("Status unavailable");
        try {arm(c,id,at);}
        catch (RuntimeException e) {
            saved.edit().remove(id).remove("repeat."+id).apply();
            throw e;
        }
    }

    static synchronized void restore(Context c) {
        long now=System.currentTimeMillis();
        for (Map.Entry<String,?> item:c.getSharedPreferences("alarms",0).getAll().entrySet()) {
            String id=item.getKey();
            if (!id.matches("[0-9a-f]{32}") || !(item.getValue() instanceof Long)) continue;
            long at=when(c,id);
            if (at<=0) continue;
            try {
                if (at>now) arm(c,id,at);
                else deliver(c,id);
            } catch (RuntimeException ignored) {}
        }
        Agenda.refresh(c);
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

    @Override public void onReceive(Context c, Intent i) {
        String action=i.getAction();
        if (Intent.ACTION_BOOT_COMPLETED.equals(action) || Intent.ACTION_MY_PACKAGE_REPLACED.equals(action)
                || Agenda.REFRESH.equals(action)) {
            PendingResult pending=goAsync();
            NoteStore.IO.execute(()->{
                try {
                    if (Agenda.REFRESH.equals(action)) Agenda.refresh(c);
                    else restore(c);
                } finally {pending.finish();}
            });
            return;
        }
        String id=i.getStringExtra("id");
        if (id!=null && id.matches("[0-9a-f]{32}")) deliver(c,id);
    }

    private static synchronized void deliver(Context c,String id) {
        long at=when(c,id), now=System.currentTimeMillis();
        if (at<=0 || now<at) return;
        String repeat=rule(c,id);
        long next=Schedule.next(at,now,repeat);
        if (next==0) c.getSharedPreferences("alarms",0).edit().remove(id).remove("repeat."+id).apply();
        else {
            c.getSharedPreferences("alarms",0).edit().putLong(id,next).apply();
            arm(c,id,next);
        }
        if (now-at>86400000L) return;
        NotificationManager nm=c.getSystemService(NotificationManager.class);
        nm.createNotificationChannel(new NotificationChannel("remind","提醒",NotificationManager.IMPORTANCE_DEFAULT));
        if (!Preflight.notifications(c,"remind")) return;
        PendingIntent open=PendingIntent.getActivity(c,0,new Intent(c,Notes.class)
            .setData(Uri.parse("secretary:note/"+id)).putExtra("focus",id),PendingIntent.FLAG_IMMUTABLE);
        Mic.announceReminder();
        nm.notify(id,80,new Notification.Builder(c,"remind")
            .setSmallIcon(android.R.drawable.ic_lock_idle_alarm).setContentTitle("80 号秘书")
            .setContentText("你有一件事到时间了").setLocalOnly(true).setAutoCancel(true)
            .setVisibility(Notification.VISIBILITY_PRIVATE).setContentIntent(open).build());
    }
}
