package top.xinmatrix.secretarylab;

import android.Manifest;
import android.app.*;
import android.content.*;
import android.content.pm.PackageManager;
import android.content.res.AssetFileDescriptor;
import android.database.Cursor;
import android.location.*;
import android.net.Uri;
import android.os.*;
import android.provider.*;
import android.widget.*;
import android.view.View;
import java.text.DateFormat;
import java.util.*;
import java.util.concurrent.*;

public class Info extends LocalPage {
    private static final int PHOTO = 10, VIDEO = 11, CONTACTS = 12, CALENDAR = 13, LOCATION = 14;
    private static final String[] PERMS = { Manifest.permission.READ_CONTACTS,
        Manifest.permission.READ_CALENDAR, Manifest.permission.ACCESS_COARSE_LOCATION };
    private final TextView[] status = new TextView[3];
    private final TextView[] result = new TextView[5];
    private final ExecutorService worker = Executors.newSingleThreadExecutor();
    private TextView audio, alarm;
    private volatile int generation;
    private final Button[] save = new Button[5];
    private final String[] drafts = new String[5];
    private Button saveAlarm;
    private String alarmDraft;
    private static final int PERSON = 15, DOCUMENTS=16;
    private TextView documents;
    private boolean titles;
    private TextView person;
    private Button savePerson;
    private String contactDraft;
    private LinearLayout events;

    private void draft(String source,String text) {
        if (text == null || text.trim().isEmpty()) return;
        startActivity(new Intent(this,Notes.class).putExtra("draft",text).putExtra("source",source));
    }

    private void settings() {
        launch(new Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
            Uri.parse("package:"+getPackageName())), -1);
    }

    @Override protected void onCreate(Bundle state) {
        super.onCreate(state);
        label(column,"权限",28);
        label(column,"你可以随时更改允许使用的内容。",14);
        button(column,"通过 Wi-Fi 传到电脑",v -> open(ObsUpload.class));
        button(column,"其他应用的通知",v -> open(Inbox.class));
        LinearLayout box;
        box=card("文件与相册","可多选照片、视频和文档供以后按名称查找。只查看文件名、类型和大小，不读取正文。最多 64 个。");
        documents=label(box,"",15);
        button(box,"选择允许查找的文件",v->launch(new Intent(Intent.ACTION_OPEN_DOCUMENT)
            .addCategory(Intent.CATEGORY_OPENABLE).setType("*/*").putExtra(Intent.EXTRA_ALLOW_MULTIPLE,true)
            .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION|Intent.FLAG_GRANT_PERSISTABLE_URI_PERMISSION),DOCUMENTS));
        button(box,"停止查找全部文件",v->{
            int left=PhoneData.forget(this);
            documents.setText(left==0?"已停止查找，原文件保留。":"仍有 "+left+" 个授权，请重试。");
        });
        box = card("临时查看照片或视频", "只看所选文件的类型和大小。");
        media(box, PHOTO, "选择一张照片");
        media(box, VIDEO, "选择一个视频");

        box = card("下一次闹钟", "仅显示系统报告的下一次时间，不修改或取消闹钟。");
        alarm = label(box, "尚未查询", 15);
        button(box, "查询下一次闹钟", v -> {
            saveAlarm.setVisibility(View.GONE);
            try {
                AlarmManager.AlarmClockInfo next = getSystemService(AlarmManager.class).getNextAlarmClock();
                alarmDraft=next==null ? null : date(next.getTriggerTime());
                saveAlarm.setVisibility(next==null ? View.GONE : View.VISIBLE);
                alarm.setText(stamp(next == null ? "系统未提供下一次闹钟" : alarmDraft));
            } catch (RuntimeException e) { alarm.setText("此设备无法查询"); }
        });
        saveAlarm=button(box,"记下时间",v -> draft("alarm",alarmDraft));
        saveAlarm.setVisibility(View.GONE);
        box=card("选择一位联系人","只查看你选中的姓名和号码。");
        button(box,"选择一个号码",v -> launch(new Intent(Intent.ACTION_PICK,
            ContactsContract.CommonDataKinds.Phone.CONTENT_URI),PERSON));
        person=label(box,"未选择",15);
        savePerson=button(box,"记下来",v -> draft("contact",contactDraft));
        savePerson.setVisibility(View.GONE);
        permission(CONTACTS, "通讯录", "授权后可查人数，也能在对话中按姓名或号码片段查找。结果只在解锁后的本机显示。");
        permission(CALENDAR, "日历", "授权后可问近期日程。开启提醒后只在手机上定期查看开始时间，系统省电时可能延迟。");
        permission(LOCATION, "位置", "仅在前台主动查询，最多等约 10 秒。你可以只允许大致位置。");

        box = card("麦克风与提醒", "聆听时会显示通知，你可以随时停止。");
        audio = label(box, "", 15);
        button(box, "管理通知", v -> {
            if (Build.VERSION.SDK_INT>=33 && !Preflight.granted(this,Manifest.permission.POST_NOTIFICATIONS))
                requestPermissions(new String[]{Manifest.permission.POST_NOTIFICATIONS},82);
            else launch(new Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS)
                .putExtra(Settings.EXTRA_APP_PACKAGE, getPackageName()), -1);
        });
        button(box, "打开系统设置", v -> launch(new Intent(
            Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.parse("package:" + getPackageName())), -1));
        button(box,"下次发送前重新询问",v -> {
            getSharedPreferences("choices",MODE_PRIVATE).edit().clear().apply();
            android.widget.Toast.makeText(this,"下次会重新询问",android.widget.Toast.LENGTH_SHORT).show();
        });
        column.removeView(box);
        column.addView(box,3);
        for (int i=0;i<column.getChildCount();i++) {
            if (!(column.getChildAt(i) instanceof LinearLayout)) continue;
            LinearLayout group=(LinearLayout)column.getChildAt(i);
            TextView header=(TextView)group.getChildAt(0);
            LinearLayout details=new LinearLayout(this);
            details.setOrientation(LinearLayout.VERTICAL);
            while (group.getChildCount()>1) {
                View child=group.getChildAt(1);
                group.removeViewAt(1);
                details.addView(child);
            }
            group.addView(details,-1,-2);
            details.setVisibility(View.GONE);
            header.setTextSize(16);
            header.setMinHeight(dp(36));
            header.setGravity(android.view.Gravity.CENTER_VERTICAL);
            header.setCompoundDrawablesWithIntrinsicBounds(null,null,icon("more",MUTED),null);
            header.setOnClickListener(v -> {
                boolean expand=details.getVisibility()==View.GONE;
                details.setVisibility(expand ? View.VISIBLE : View.GONE);
                header.setCompoundDrawablesWithIntrinsicBounds(null,null,icon(expand?"less":"more",MUTED),null);
                if (expand) group.post(() -> scroll.smoothScrollTo(0,group.getTop()-dp(8)));
            });
        }
    }

    private String date(long millis) {
        return DateFormat.getDateTimeInstance(DateFormat.SHORT, DateFormat.SHORT).format(new Date(millis));
    }

    private String stamp(String text) {
        return text + "  ·  查看于 " + DateFormat.getTimeInstance(DateFormat.MEDIUM).format(new Date());
    }

    private void launch(Intent intent, int code) {
        try {
            if (code < 0) startActivity(intent);
            else startActivityForResult(intent, code);
        } catch (ActivityNotFoundException | SecurityException e) {
            Toast.makeText(this, "系统没有提供此入口", Toast.LENGTH_SHORT).show();
        }
    }

    private void media(LinearLayout box, int code, String title) {
        button(box, title, v -> launch(new Intent(Intent.ACTION_OPEN_DOCUMENT)
            .addCategory(Intent.CATEGORY_OPENABLE).setType(code == PHOTO ? "image/*" : "video/*"), code));
        result[code - PHOTO] = label(box, "未选择", 15);
        save[code-PHOTO]=button(box,"保存类型与大小",v ->
            draft(code==PHOTO?"photo":"video",drafts[code-PHOTO]));
        save[code-PHOTO].setVisibility(View.GONE);
    }

    @Override protected void onActivityResult(int code, int response, Intent data) {
        super.onActivityResult(code, response, data);
        if (code==DOCUMENTS) {
            if (response!=RESULT_OK || data==null || !Assistant.unlocked(this)) return;
            Set<Uri> selected=new LinkedHashSet<>();
            if (data.getData()!=null) selected.add(data.getData());
            ClipData list=data.getClipData();
            if (list!=null) for (int i=0;i<list.getItemCount() && i<PhoneData.FILE_LIMIT;i++)
                selected.add(list.getItemAt(i).getUri());
            int added=PhoneData.grant(this,selected);
            Toast.makeText(this,"本次获准 "+added+" 个，合计最多 64 个",Toast.LENGTH_LONG).show();
            return;
        }
        if (code==PERSON) {
            savePerson.setVisibility(View.GONE);
            contactDraft=null;
            Uri chosen=data==null ? null : data.getData();
            if (response!=RESULT_OK || chosen==null || !"content".equals(chosen.getScheme())
                    || !ContactsContract.AUTHORITY.equals(chosen.getAuthority())) {
                person.setText("已取消或系统未提供此号码");
                return;
            }
            final int token=generation;
            worker.execute(() -> {
                String value=null;
                try (Cursor row=getContentResolver().query(chosen,new String[]{
                    ContactsContract.CommonDataKinds.Phone.DISPLAY_NAME,
                    ContactsContract.CommonDataKinds.Phone.NUMBER},null,null,null)) {
                    if (row!=null && row.moveToFirst() && !row.isNull(1))
                        value=(row.isNull(0)?"":row.getString(0)+"  ")+row.getString(1);
                } catch (Exception ignored) {}
                String entry=value;
                runOnUiThread(() -> {
                    if (token!=generation || isDestroyed()) return;
                    contactDraft=entry;
                    person.setText(entry==null?"未取得所选号码":entry);
                    savePerson.setVisibility(entry==null?View.GONE:View.VISIBLE);
                });
            });
            return;
        }
        if (code != PHOTO && code != VIDEO) return;
        save[code-PHOTO].setVisibility(View.GONE);
        Uri uri = data == null ? null : data.getData();
        if (response != RESULT_OK || uri == null || !"content".equals(uri.getScheme())) {
            result[code - PHOTO].setText("已取消或文件不可用");
            return;
        }
        inspect(code, () -> {
            String type = getContentResolver().getType(uri);
            if (type == null || !type.startsWith(code == PHOTO ? "image/" : "video/"))
                throw new IllegalArgumentException();
            try (AssetFileDescriptor file = getContentResolver().openAssetFileDescriptor(uri, "r")) {
                if (file == null) throw new java.io.IOException();
                long size = file.getLength();
                return type + (size < 0 ? "  ·  大小未知" : "  ·  " +
                    android.text.format.Formatter.formatFileSize(this, size));
            }
        });
    }

    private void permission(int code, String title, String purpose) {
        LinearLayout box = card(title, purpose);
        status[code - CONTACTS] = label(box, "", 15);
        button(box, "查看一次", v -> {
            titles=false;
            if (allowed(code)) read(code);
            else requestPermissions(new String[]{PERMS[code - CONTACTS]}, code);
        });
        result[code - PHOTO] = label(box, "尚未查询", 15);
        if (code==CALENDAR) {
            button(box,"选择一条日程",v -> {
                titles=true;
                if (allowed(code)) read(code);
                else requestPermissions(new String[]{Manifest.permission.READ_CALENDAR},code);
            });
            Button alerts=calendarAlerts=button(box,Agenda.enabled(this)?"关闭日程提醒":"提前 15 分钟提醒我",null);
            alerts.setOnClickListener(v -> {
                if (Agenda.enabled(this)) {
                    Agenda.configure(this,false);
                    alerts.setText("提前 15 分钟提醒我");
                } else if (!allowed(CALENDAR)) {
                    requestPermissions(new String[]{Manifest.permission.READ_CALENDAR},85);
                } else if (!Preflight.notifications(this,"remind")) {
                    if (Build.VERSION.SDK_INT>=33 && !Preflight.granted(this,Manifest.permission.POST_NOTIFICATIONS))
                        requestPermissions(new String[]{Manifest.permission.POST_NOTIFICATIONS},86);
                    else launch(new Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS)
                        .putExtra(Settings.EXTRA_APP_PACKAGE,getPackageName()),-1);
                } else {
                    alerts.setText("关闭日程提醒");
                    NoteStore.IO.execute(()->Agenda.configure(getApplicationContext(),true));
                }
            });
            events=new LinearLayout(this);
            events.setOrientation(LinearLayout.VERTICAL);
            box.addView(events,-1,-2);
        }
        if (code==LOCATION) {
            button(box,"请求精确位置",v->{
                if (DeviceData.precise(this)) read(LOCATION);
                else requestPermissions(new String[]{Manifest.permission.ACCESS_COARSE_LOCATION,
                    Manifest.permission.ACCESS_FINE_LOCATION},87);
            });
            button(box,"打开定位设置",v->launch(new Intent(Settings.ACTION_LOCATION_SOURCE_SETTINGS),-1));
            save[code-PHOTO]=button(box,"记下位置",v -> {
                if (allowed(code)) draft("location",drafts[code-PHOTO]);
            });
            save[code-PHOTO].setVisibility(View.GONE);
        }
        button(box,"在系统中管理"+title+"权限",v -> settings());
    }

    private Button calendarAlerts;

    private boolean allowed(int code) {
        return checkSelfPermission(PERMS[code - CONTACTS]) == PackageManager.PERMISSION_GRANTED;
    }

    @Override public void onRequestPermissionsResult(int code, String[] names, int[] grants) {
        super.onRequestPermissionsResult(code, names, grants);
        if (code==87) {
            if (allowed(LOCATION)) read(LOCATION);
            else result[LOCATION-PHOTO].setText("未获得位置权限。");
            return;
        }
        if (code==85 || code==86) {
            if (grants.length==1 && grants[0]==PackageManager.PERMISSION_GRANTED && !Agenda.enabled(this))
                calendarAlerts.post(()->calendarAlerts.performClick());
            return;
        }
        if (code < CONTACTS || code > LOCATION) return;
        if (grants.length == 1 && allowed(code)) read(code);
        else result[code - PHOTO].setText("未授权，未读取。可在下方系统设置中管理");
    }

    @Override protected void onResume() {
        super.onResume();
        documents.setText("已允许查找 "+PhoneData.grants(this).size()+" 个文件");
        for (int i = CONTACTS; i <= LOCATION; i++) {
            status[i - CONTACTS].setText(allowed(i) ? "已授权" : "未授权");
            if (!allowed(i) && !result[i - PHOTO].getText().toString().startsWith("未授权"))
                result[i - PHOTO].setText("尚未查询");
        }
        if (!allowed(CALENDAR)) events.removeAllViews();
        if (allowed(LOCATION)) status[LOCATION-CONTACTS].setText(DeviceData.precise(this)?"已允许精确位置":"仅允许大致位置");
        if (!allowed(LOCATION)) save[LOCATION-PHOTO].setVisibility(View.GONE);
        boolean mic = checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED;
        NotificationManager nm = getSystemService(NotificationManager.class);
        NotificationChannel channel = nm.getNotificationChannel("mic");
        boolean notify = nm.areNotificationsEnabled() &&
            (channel == null || channel.getImportance() != NotificationManager.IMPORTANCE_NONE);
        audio.setText("麦克风 " + (mic ? "已允许" : "未允许") + "  ·  通知 " + (notify ? "已开启" : "已关闭"));
    }

    private void inspect(int code, Callable<String> query) {
        TextView view = result[code - PHOTO];
        view.setText("正在读取…");
        if (save[code-PHOTO]!=null) save[code-PHOTO].setVisibility(View.GONE);
        int token = generation;
        worker.execute(() -> {
            String text;
            boolean valid=false;
            try { text = query.call(); valid=text!=null; }
            catch (SecurityException e) { text = "无权读取，检查系统授权"; }
            catch (Exception e) { text = code==LOCATION ? "未获得新位置，请检查定位开关或稍后重试。" : "读取失败，数据源可能不可用"; }
            String message = stamp(text==null?"没有可用的缓存位置":text);
            String data=valid?text:null;
            runOnUiThread(() -> {
                if (generation == token && !isFinishing() && !isDestroyed())
                {
                    boolean ok=code<CONTACTS || allowed(code);
                    view.setText(ok ? message : "授权已失效");
                    if (save[code-PHOTO]!=null && ok && data!=null) {
                        drafts[code-PHOTO]=data;
                        save[code-PHOTO].setVisibility(View.VISIBLE);
                    }
                }
            });
        });
    }

    private void read(int code) {
        if (code==CALENDAR) events.removeAllViews();
        boolean choose=code==CALENDAR && titles;
        int token=generation;
        inspect(code, () -> {
            if (!allowed(code)) throw new SecurityException();
            if (choose) {
                long now=System.currentTimeMillis();
                List<String> list=new ArrayList<>();
                try (Cursor rows=CalendarContract.Instances.query(getContentResolver(),
                        new String[]{CalendarContract.Instances.BEGIN,CalendarContract.Instances.TITLE},
                        now,now+86400000L)) {
                    if (rows==null) return "日历不可用";
                    while (list.size()<20 && rows.moveToNext())
                        list.add(date(rows.getLong(0))+"  "+(rows.isNull(1)?"无标题":rows.getString(1)));
                }
                runOnUiThread(() -> {
                    if (token!=generation || isDestroyed() || !allowed(code)) return;
                    events.removeAllViews();
                    for (String event : list) button(events,event,v -> {
                        if (allowed(code)) draft("calendar",event);
                    });
                });
                return list.isEmpty()?"未来 24 小时没有可见日程":"点击一项核对并保存";
            }
            if (code == LOCATION) {
                PhoneData.Result value=PhoneData.query(this,"location","",()->generation==token);
                if (!"ok".equals(value.status)) throw new java.io.IOException(value.message);
                return value.render();
            }
            long now = System.currentTimeMillis();
            try (Cursor rows = code == CONTACTS ?
                    getContentResolver().query(ContactsContract.Contacts.CONTENT_URI,
                        new String[]{ContactsContract.Contacts._ID}, null, null, null) :
                    CalendarContract.Instances.query(getContentResolver(),
                        new String[]{CalendarContract.Instances.EVENT_ID}, now, now + 86400000L)) {
                if (rows == null) return "数据源不可用";
                return (code == CONTACTS ? "可见联系人 " : "未来 24 小时日程 ") + rows.getCount() + " 条";
            }
        });
    }

    @Override protected void onStop() {
        generation++;
        for (TextView v : result) v.setText("未查看");
        alarm.setText("未查看");
        contactDraft=alarmDraft=null;
        person.setText("未选择");
        saveAlarm.setVisibility(View.GONE);
        savePerson.setVisibility(View.GONE);
        Arrays.fill(drafts,null);
        for (Button b:save) if (b!=null) b.setVisibility(View.GONE);
        events.removeAllViews();
        super.onStop();
    }

    @Override protected void onDestroy() {
        worker.shutdownNow();
        super.onDestroy();
    }
}
