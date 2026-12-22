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

    @Override protected void onCreate(Bundle state) {
        super.onCreate(state);
        label(column, "手机信息与权限", 26);
        label(column, "本页信息不同步电脑或云端。仅主动保存的文字进入记忆。\n“查看一次”只查询一次，系统授权可能保留，可在下方撤销。", 15);
        LinearLayout box = card("备忘录与本机记忆", "手动输入或粘贴一条笔记，确认后加密保存。不能读取小米笔记整库。");
        button(box, "打开本机记忆", v -> startActivity(new Intent(this, Notes.class)));

        box = card("相册与视频", "系统文件选择器每次只选一项。仅读取类型和大小，不复制或保留文件。云盘可能会联网。");
        media(box, PHOTO, "选择一张照片");
        media(box, VIDEO, "选择一个视频");

        box = card("下一次闹钟", "仅显示系统报告的下一次时间，不修改或取消闹钟。");
        alarm = label(box, "尚未查询", 15);
        button(box, "查询下一次闹钟", v -> {
            try {
                AlarmManager.AlarmClockInfo next = getSystemService(AlarmManager.class).getNextAlarmClock();
                alarm.setText(stamp(next == null ? "系统未提供下一次闹钟" : date(next.getTriggerTime())));
            } catch (RuntimeException e) { alarm.setText("此设备无法查询"); }
        });
        permission(CONTACTS, "通讯录", "系统授予读取通讯录权限。本次只查联系人数量，不取姓名和号码。");
        permission(CALENDAR, "日历", "系统授予读取日历权限。本次只统计未来 24 小时内的可见日程，不读取标题。");
        permission(LOCATION, "大致位置", "仅查看系统缓存的网络粗略位置与记录时间，可能已过期。不持续定位。");

        box = card("收音与通知", "仅用于收音状态和停止按钮。未接入其他应用的通知或消息。");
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
    }

    @Override protected void onActivityResult(int code, int response, Intent data) {
        super.onActivityResult(code, response, data);
        if (code != PHOTO && code != VIDEO) return;
        Uri uri = data == null ? null : data.getData();
        if (response != RESULT_OK || uri == null || !"content".equals(uri.getScheme())) {
            result[code - PHOTO].setText("已取消或文件不可用");
            return;
        }
        inspect(code, () -> {
            String type = getContentResolver().getType(uri);
            if (type == null || !type.startsWith(code == PHOTO ? "image/" : "video/"))
                return "类型不匹配";
            try (AssetFileDescriptor file = getContentResolver().openAssetFileDescriptor(uri, "r")) {
                if (file == null) return "无法打开";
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
            if (allowed(code)) read(code);
            else requestPermissions(new String[]{PERMS[code - CONTACTS]}, code);
        });
        result[code - PHOTO] = label(box, "尚未查询", 15);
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
        int token = generation;
        worker.execute(() -> {
            String text;
            try { text = query.call(); }
            catch (SecurityException e) { text = "无权读取，检查系统授权"; }
            catch (Exception e) { text = "读取失败，数据源可能不可用"; }
            String message = stamp(text);
            runOnUiThread(() -> {
                if (generation == token && !isFinishing() && !isDestroyed())
                    view.setText(code < CONTACTS || allowed(code) ? message : "授权已失效");
            });
        });
    }

    private void read(int code) {
        inspect(code, () -> {
            if (!allowed(code)) return "需要授权";
            if (code == LOCATION) {
                LocationManager service = getSystemService(LocationManager.class);
                if (!service.isProviderEnabled(LocationManager.NETWORK_PROVIDER))
                    return "网络定位未开启或不支持";
                Location loc = service.getLastKnownLocation(LocationManager.NETWORK_PROVIDER);
                return loc == null ? "没有缓存位置" : String.format(Locale.ROOT,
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
        super.onStop();
    }

    @Override protected void onDestroy() {
        worker.shutdownNow();
        super.onDestroy();
    }
}
