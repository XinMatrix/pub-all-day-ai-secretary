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
    private int generation;
    private final Button[] save = new Button[5];
    private final String[] drafts = new String[5];
    private Button saveAlarm;
    private String alarmDraft;
    private static final int PERSON = 15;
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
        label(column, "手机信息与权限", 26);
        label(column, "查看仅限本机。选择文字后可核对并存入记忆，发送到电脑要另行确认。系统授权可能保留，可逐项撤销。", 15);
        button(column,"通知收件箱 · 单独管理",v -> open(Inbox.class));
        LinearLayout box = card("备忘录与本机记忆", "手动输入或粘贴一条笔记，确认后加密保存。不能读取小米笔记整库。");
        button(box, "打开本机记忆", v -> startActivity(new Intent(this, Notes.class)));

        box = card("相册与视频", "系统文件选择器每次只选一项。仅读取类型和大小，不复制或保留文件。云盘可能会联网。");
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
        saveAlarm=button(box,"将时间存入记忆",v -> draft("alarm",alarmDraft));
        saveAlarm.setVisibility(View.GONE);
        box=card("选择一位联系人","通过系统选择器，只查看选中号码及显示名。部分机型可能不支持。");
        button(box,"选择一个号码",v -> launch(new Intent(Intent.ACTION_PICK,
            ContactsContract.CommonDataKinds.Phone.CONTENT_URI),PERSON));
        person=label(box,"未选择",15);
        savePerson=button(box,"核对并存入记忆",v -> draft("contact",contactDraft));
        savePerson.setVisibility(View.GONE);
        permission(CONTACTS, "通讯录统计", "需读取权限。仅统计可见联系人数量，不读取姓名和号码。");
        permission(CALENDAR, "日历", "默认统计未来 24 小时的日程数量。另点选择才会展示前 20 项标题和开始时间。");
        permission(LOCATION, "大致位置", "仅查看系统缓存的网络粗略位置与记录时间，可能已过期。不持续定位。");

        box = card("收音与通知", "此处管理本应用收音和提醒通知。其他应用通知须在收件箱另行开启。");
        audio = label(box, "", 15);
        button(box, "管理本应用通知", v -> launch(new Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS)
            .putExtra(Settings.EXTRA_APP_PACKAGE, getPackageName()), -1));
        button(box, "打开系统设置管理授权", v -> launch(new Intent(
            Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.parse("package:" + getPackageName())), -1));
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
            events=new LinearLayout(this);
            events.setOrientation(LinearLayout.VERTICAL);
            box.addView(events,-1,-2);
        }
        if (code==LOCATION) {
            save[code-PHOTO]=button(box,"核对位置并存入记忆",v -> {
                if (allowed(code)) draft("location",drafts[code-PHOTO]);
            });
            save[code-PHOTO].setVisibility(View.GONE);
        }
        button(box,"在系统中管理"+title+"权限",v -> settings());
    }

    private boolean allowed(int code) {
        return checkSelfPermission(PERMS[code - CONTACTS]) == PackageManager.PERMISSION_GRANTED;
    }

    @Override public void onRequestPermissionsResult(int code, String[] names, int[] grants) {
        super.onRequestPermissionsResult(code, names, grants);
        if (code < CONTACTS || code > LOCATION) return;
        if (grants.length == 1 && allowed(code)) read(code);
        else result[code - PHOTO].setText("未授权，未读取。可在下方系统设置中管理");
    }

    @Override protected void onResume() {
        super.onResume();
        for (int i = CONTACTS; i <= LOCATION; i++) {
            status[i - CONTACTS].setText(allowed(i) ? "已授权" : "未授权");
            if (!allowed(i) && !result[i - PHOTO].getText().toString().startsWith("未授权"))
                result[i - PHOTO].setText("尚未查询");
        }
        if (!allowed(CALENDAR)) events.removeAllViews();
        if (!allowed(LOCATION)) save[LOCATION-PHOTO].setVisibility(View.GONE);
        boolean mic = checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED;
        NotificationManager nm = getSystemService(NotificationManager.class);
        NotificationChannel channel = nm.getNotificationChannel("mic");
        boolean notify = nm.areNotificationsEnabled() &&
            (channel == null || channel.getImportance() != NotificationManager.IMPORTANCE_NONE);
        PowerManager power = getSystemService(PowerManager.class);
        String background = Build.VERSION.SDK_INT < 28 ? "系统未提供状态" :
            getSystemService(ActivityManager.class).isBackgroundRestricted() ? "受限" : "未报告限制";
        audio.setText("麦克风 " + (mic ? "已授权" : "未授权") + "  ·  收音通知 " + (notify ? "允许" : "关闭")
            + "\n省电模式 " + (power.isPowerSaveMode() ? "开启" : "关闭") + "  ·  后台运行 " + background
            + "\n厂商额外限制需以锁屏实测为准。");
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
            catch (Exception e) { text = "读取失败，数据源可能不可用"; }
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
                LocationManager service = getSystemService(LocationManager.class);
                if (!service.isProviderEnabled(LocationManager.NETWORK_PROVIDER))
                    return null;
                Location loc = service.getLastKnownLocation(LocationManager.NETWORK_PROVIDER);
                return loc == null ? null : String.format(Locale.ROOT,
                    "约 %.2f, %.2f  ·  记录于 %s", loc.getLatitude(), loc.getLongitude(), date(loc.getTime()));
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
