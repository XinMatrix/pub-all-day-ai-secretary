package top.xinmatrix.secretarylab;

import android.Manifest;
import android.app.*;
import android.content.*;
import android.database.Cursor;
import android.provider.CalendarContract;
import android.provider.CalendarContract.Instances;
import java.text.DateFormat;
import java.util.*;
import org.json.*;

/** Private calendar titles are queried only on an explicit agenda question. */
final class Agenda {
    static final String REFRESH="secretary.refresh.calendar";
    private static final long LEAD=15*60000L;
    private static SharedPreferences prefs(Context c) {return c.getSharedPreferences("agenda",0);}
    static boolean enabled(Context c) {return prefs(c).getBoolean("enabled",false);}
    private static boolean readable(Context c) {
        return Preflight.granted(c,Manifest.permission.READ_CALENDAR);
    }
    private static PendingIntent poll(Context c) {
        return PendingIntent.getBroadcast(c,81,new Intent(c,Reminder.class).setAction(REFRESH),
            PendingIntent.FLAG_IMMUTABLE);
    }

    static void configure(Context c,boolean enable) {
        prefs(c).edit().putBoolean("enabled",enable).apply();
        if (!enable) {
            c.getSystemService(AlarmManager.class).cancel(poll(c));
            c.getSystemService(NotificationManager.class).cancel(81);
        } else refresh(c);
    }

    // Only times are needed to schedule an alert. Recheck close to delivery
    // so moved events and cancellations don't generate stale notifications.
    static void refresh(Context c) {
        if (!enabled(c)) return;
        if (!readable(c)) {configure(c,false);return;}
        long now=System.currentTimeMillis();
        long next=now+6*3600000L;
        long soon=0;
        try (Cursor rows=Instances.query(c.getContentResolver(),
                new String[]{Instances.BEGIN,Instances.ALL_DAY},now,now+86400000L)) {
            while (rows!=null && rows.moveToNext()) {
                long start=rows.getLong(0);
                if (rows.getInt(1)!=0 || start<=now) continue;
                if (start-LEAD>now) next=Math.min(next,start-LEAD);
                else if (start>prefs(c).getLong("sent",0)) soon=Math.max(soon,start);
            }
        } catch (SecurityException e) {configure(c,false);return;}
        catch (RuntimeException ignored) {next=now+1800000L;}
        if (!enabled(c)) return;
        if (soon!=0 && Preflight.notifications(c,"remind")) {
            NotificationManager nm=c.getSystemService(NotificationManager.class);
            nm.createNotificationChannel(new NotificationChannel("remind","提醒",NotificationManager.IMPORTANCE_DEFAULT));
            Intent calendar=new Intent(Intent.ACTION_VIEW,
                CalendarContract.CONTENT_URI.buildUpon().appendPath("time").appendPath(Long.toString(soon)).build());
            PendingIntent open=PendingIntent.getActivity(c,81,calendar,PendingIntent.FLAG_IMMUTABLE);
            try {
                nm.notify(81,new Notification.Builder(c,"remind")
                    .setSmallIcon(android.R.drawable.ic_lock_idle_alarm).setContentTitle("80 号秘书")
                    .setContentText("有日程快开始了").setVisibility(Notification.VISIBILITY_PRIVATE)
                    .setLocalOnly(true).setAutoCancel(true).setContentIntent(open).build());
                prefs(c).edit().putLong("sent",soon).apply();
            } catch (SecurityException ignored) {}
        }
        if (enabled(c)) c.getSystemService(AlarmManager.class).setAndAllowWhileIdle(
            AlarmManager.RTC_WAKEUP,next,poll(c));
    }

    static String upcoming(Context c,int hours) throws Exception {
        if (hours<1 || hours>168 || !Assistant.unlocked(c)) return "请先解锁手机。";
        long now=System.currentTimeMillis(), end=now+hours*3600000L;
        JSONArray notes=new NoteStore(c).identified();
        TreeMap<Long,List<String>> items=new TreeMap<>();
        for (int i=0;i<notes.length();i++) {
            JSONObject row=notes.getJSONObject(i);
            long at=Reminder.when(c,row.getString("id"));
            if (at>now && at<=end) items.computeIfAbsent(at,x->new ArrayList<>()).add(row.getString("text"));
        }
        boolean calendar=readable(c);
        if (calendar) {
            try (Cursor rows=Instances.query(c.getContentResolver(),
                new String[]{Instances.BEGIN,Instances.TITLE},now,end)) {
                while (rows!=null && rows.moveToNext()) {
                    long at=rows.getLong(0);
                    if (at>now && at<=end)
                        items.computeIfAbsent(at,x->new ArrayList<>()).add(rows.isNull(1)?"日程":rows.getString(1));
                }
            } catch (RuntimeException e) { calendar=false; }
        }
        StringBuilder answer=new StringBuilder();
        DateFormat fmt=DateFormat.getDateTimeInstance(DateFormat.SHORT,DateFormat.SHORT);
        int count=0;
        for (Map.Entry<Long,List<String>> entry:items.entrySet()) for (String text:entry.getValue()) {
            if (count++>=5) continue;
            if (answer.length()>0) answer.append("\n");
            answer.append(fmt.format(new Date(entry.getKey()))).append("  ").append(text,0,Math.min(text.length(),100));
        }
        if (count==0) answer.append("接下来 ").append(hours).append(" 小时没查到安排。");
        if (count>5) answer.append("\n另有 ").append(count-5).append(" 项。");
        if (!calendar) answer.append("\n只查了手机提醒，未读取系统日历。");
        return answer.toString();
    }
}
