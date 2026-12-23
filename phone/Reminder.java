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
        c.getSharedPreferences("alarms",0).edit().remove(id).apply();
    }

    static long when(Context c,String id) {
        SharedPreferences saved=c.getSharedPreferences("alarms",0);
        int boot=Settings.Global.getInt(c.getContentResolver(),Settings.Global.BOOT_COUNT,-1);
        return saved.getInt("boot",-2)==boot ? saved.getLong(id,0) : 0;
    }

    static void schedule(Context c,String id,long at) {
        if (at<=System.currentTimeMillis() || !Preflight.notifications(c,"remind"))
            throw new IllegalStateException("Cannot schedule");
        c.getSystemService(AlarmManager.class).setAndAllowWhileIdle(
            AlarmManager.RTC_WAKEUP,at,alarm(c,id));
        SharedPreferences saved=c.getSharedPreferences("alarms",0);
        int boot=Settings.Global.getInt(c.getContentResolver(),Settings.Global.BOOT_COUNT,-1);
        SharedPreferences.Editor update=saved.edit();
        if (saved.getInt("boot",-2)!=boot) update.clear();
        update.putInt("boot",boot).putLong(id,at);
        if (!update.commit()) throw new IllegalStateException("Status unavailable");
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
        String id=i.getStringExtra("id");
        if (id==null || when(c,id)==0) return;
        c.getSharedPreferences("alarms",0).edit().remove(id).apply();
        NotificationManager nm=c.getSystemService(NotificationManager.class);
        nm.createNotificationChannel(new NotificationChannel("remind","记忆提醒",NotificationManager.IMPORTANCE_DEFAULT));
        if (!Preflight.notifications(c,"remind")) return;
        PendingIntent open=PendingIntent.getActivity(c,0,new Intent(c,Notes.class)
            .setData(Uri.parse("secretary:note/"+id)).putExtra("focus",id),PendingIntent.FLAG_IMMUTABLE);
        Mic.announceReminder();
        nm.notify(id,80,new Notification.Builder(c,"remind")
            .setSmallIcon(android.R.drawable.ic_lock_idle_alarm).setContentTitle("80 号秘书")
            .setContentText("有一条记忆待查看").setLocalOnly(true).setAutoCancel(true)
            .setVisibility(Notification.VISIBILITY_PRIVATE).setContentIntent(open).build());
    }
}
