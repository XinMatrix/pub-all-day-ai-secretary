package top.xinmatrix.secretarylab;

import android.Manifest;
import android.app.*;
import android.content.*;
import android.content.pm.PackageManager;
import android.location.LocationManager;
import android.os.Build;
import android.provider.*;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.*;
import javax.net.ssl.*;
import org.json.JSONObject;

/** No mic, provider queries, app launches, permission prompts or model calls. */
final class Preflight {
    static final String[] NAMES = {"手机后台收音","手机与电脑加密通信","电脑录音加密存储",
        "语音唤醒、问答、打断与多轮","手机权限管理","相册与视频","通讯录","日历",
        "定位与闹钟","备忘录","手机信息同步到电脑","其他应用通知","个人长期记忆",
        "主动提醒","语音指挥电脑","产品界面"};
    static final ExecutorService IO = Executors.newSingleThreadExecutor();
    static final class Result {
        final String[] lines = new String[NAMES.length];
        String summary;
        String update="", updateManifest="", route="";
        boolean connected;
        String wake="马斯克";
    }

    static boolean granted(Context c, String p) {
        return c.checkSelfPermission(p) == PackageManager.PERMISSION_GRANTED;
    }

    static boolean notifications(Context c, String id) {
        NotificationManager nm = c.getSystemService(NotificationManager.class);
        NotificationChannel ch = nm.getNotificationChannel(id);
        return nm.areNotificationsEnabled() && (ch == null || ch.getImportance() != 0);
    }

    private static boolean installed(Context c, Class<?> type) {
        return new Intent(c,type).resolveActivity(c.getPackageManager()) != null;
    }

    private static boolean networkLocation(Context c) {
        try { return DeviceData.available(c); }
        catch (RuntimeException ignored) { return false; }
    }

    private static boolean picker(Context c, String type) {
        return new Intent(Intent.ACTION_OPEN_DOCUMENT).addCategory(Intent.CATEGORY_OPENABLE)
            .setType(type).resolveActivity(c.getPackageManager()) != null;
    }

    private static boolean voiceProbe() {
        try {
            short[] samples = WakeTone.samples();
            if (samples.length!=WakeTone.NOTE*2+WakeTone.GAP) return false;
            BargeGate gate = new BargeGate();
            return gate.feed(new byte[3200],true,true,(bytes,cut) -> {});
        } catch (Exception e) { return false; }
    }

    private static Result check(Context c,boolean startup) {
        Result result = new Result();
        String[] r = result.lines;
        JSONObject pc=null;
        String link="电脑未连接";
        String route;
        try {
            route=Peer.route(c);
            result.route=route.isEmpty()?"局域网":"内网穿透";
        } catch(IOException e) {
            route=null;
            link="连接配置异常，请恢复默认连接";
        }
        if(route!=null) try (SSLSocket socket=Peer.dial(c,unused -> {},route)) {
            BufferedReader reader=new BufferedReader(new InputStreamReader(socket.getInputStream(),StandardCharsets.UTF_8));
            String ack=Peer.authenticate(reader,socket.getOutputStream(),startup?"check/1":"status/1");
            if (ack!=null && ack.startsWith("{")) {
                pc=new JSONObject(ack);
                result.connected=true;
                JSONObject offer=pc.optJSONObject("update");
                if(Updater.newer(c,offer)) {
                    result.update=offer.optString("name");
                    result.updateManifest=offer.toString();
                }
                result.wake=pc.optString("wake",result.wake);
                link="已连接";
            } else link="WAIT".equals(ack)?"请稍后重试":"请在电脑上检查手机连接";
        } catch (SSLException | java.security.GeneralSecurityException e) {
            link="无法确认电脑身份";
        } catch (Exception e) {
            if(!route.isEmpty()) link="中转暂时连不上，请检查网络和电脑后台";
        }
        result.summary=link;
        if (!startup) return result;
        r[1] = link;
        boolean mic = granted(c,Manifest.permission.RECORD_AUDIO);
        r[0] = !mic ? "待授权 · 麦克风" : !notifications(c,"mic") ? "待开启收音通知" :
            Build.VERSION.SDK_INT >= 28 && c.getSystemService(ActivityManager.class).isBackgroundRestricted()
            ? "系统限制后台运行" : "权限就绪 · 锁屏需实测";
        r[2] = pc == null ? "待连接核对归档目录" : pc.optBoolean("archive") ?
            "加密读写通过 · 需实录验证" : pc.optBoolean("archive_enabled") ?
            "电脑归档读写异常" : "电脑未启用录音归档";
        r[3] = !voiceProbe() ? "本机提示音或打断自测异常" :
            pc == null ? "双响生成与打断自测通过 · 电脑待连接" :
            !pc.optBoolean("dialogue") ? "电脑对话状态自测异常" :
            !pc.optBoolean("cloud") ? "电脑未配置云端" :
            pc.optString("wake")+" · "+(pc.optBoolean("audio") ? "声音优先" : "转写唤醒")+" · 待实测";
        r[4] = installed(c,Info.class) ? "已注册 · 每种来源单独管理" : "入口异常";
        r[5] = "照片"+(picker(c,"image/*") ? "可选" : "缺选择器")+" · 视频"+
            (picker(c,"video/*") ? "可选" : "缺选择器")+" · 仅元数据";
        r[6] = granted(c,Manifest.permission.READ_CONTACTS) ? "已授权 · 按需读取" : "按条件查询待授权 · 可单选联系人";
        r[7] = granted(c,Manifest.permission.READ_CALENDAR) ? "已授权 · 可按需查看" : "待授权 · 未读取日程";
        r[8] = (granted(c,Manifest.permission.ACCESS_COARSE_LOCATION) ?
            networkLocation(c)
            ? (DeviceData.precise(c)?"精确位置已授权":"大致位置已授权") : "定位不可用" : "位置待授权") +
            (c.getSystemService(AlarmManager.class) != null ? " · 闹钟服务可用" : " · 闹钟服务异常");
        r[9] = installed(c,Notes.class) ? "可手动录入 · 不读取其他应用笔记" : "入口异常";
        r[10] = pc == null ? "待连接 · 无自动发送" : pc.optBoolean("memory") ?
            "加密库读写通过 · 每条发送前确认" : pc.optBoolean("memory_enabled") ?
            "记忆库读写异常" : "电脑未开启记忆接收";
        try { r[11]=Inbox.status(c); }
        catch (RuntimeException e) { r[11]="系统不支持查询通知访问状态"; }
        try {
            r[12] = NoteStore.status(c)+" · 支持本机检索";
        } catch (Exception e) { r[12] = "密钥异常 · 请保留应用数据"; }
        r[13] = notifications(c,"remind") ? "可手动或语音定时 · 送达需实测" : "待开启提醒通知";
        r[14] = pc==null ? "电脑工具待连接" : !pc.optBoolean("assistant") ? "请更新电脑服务" :
            !pc.optBoolean("cloud") ? "意图解析未配置" : pc.optBoolean("drafts") ?
            "计算、空间查询、确认保存草稿" : "计算、空间查询 · 未启用草稿";
        r[15] = installed(c,Main.class) && installed(c,Notes.class) && installed(c,Info.class)
            && installed(c,Inbox.class) ? "页面正常" : "页面异常";
        return result;
    }

    static void run(Activity page, boolean startup, java.util.function.Consumer<Result> done) {
        IO.execute(() -> {
            Result result;
            try { result = check(page.getApplicationContext(),startup); }
            catch (Exception e) {
                result = new Result();
                java.util.Arrays.fill(result.lines, "未完成 · 请重试");
                result.summary = "请重新连接";
            }
            Result ready = result;
            page.runOnUiThread(() -> {
                if (!page.isFinishing() && !page.isDestroyed()) done.accept(ready);
            });
        });
    }
}
