package top.xinmatrix.secretarylab;

import android.app.*;
import android.content.*;
import android.net.Uri;
import android.os.SystemClock;
import android.view.WindowManager;
import android.widget.Toast;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.util.*;
import javax.net.ssl.SSLSocket;
import org.json.*;

/** A query is not consent to sync. The model never receives an action ticket for these rows. */
final class PhoneActions {
    private static final String[] kinds={"contacts","calendar","notifications","files","photos","videos",
        "alarm","location","battery","network","phone_storage","device","audio"};
    private static final String[] names={"联系人","未来一周日历","新通知","已选文件","已选照片","已选视频",
        "下一次闹钟","当前位置","电量与充电","网络","手机空间","手机信息","音频输出"};
    private static final Map<String,String> labels=new HashMap<>();
    static {
        String[] parts={"name 名称","number 号码","title 标题","begin 开始","end 结束","allDay 全天",
            "mime 类型","bytes 字节数","at 时间","latitude 纬度","longitude 经度","time 定位时间",
            "accuracyMeters 估计精度（米）","source 定位来源","coordinateSystem 坐标来源","mock 模拟位置",
            "precisePermission 精确位置权限","percent 电量百分比","charging 正在充电","powerSave 省电模式",
            "transport 连接方式","validated 互联网可用","metered 按量计费","available 可用字节","total 总字节",
            "outputs 可用输出","model 机型","android 系统版本","zone 时区"};
        for(String part:parts) {int i=part.indexOf(' ');labels.put(part.substring(0,i),part.substring(i+1));}
    }
    private final Main page;
    private AlertDialog dialog;
    private boolean transferring;
    private PhoneData.Result previewed;
    void expire(){if(previewed!=null && (previewed!=Assistant.reading || SystemClock.elapsedRealtime()>=Assistant.until)) dismiss();}
    PhoneActions(Main page){this.page=page;}
    void dismiss(){if(dialog!=null)dialog.dismiss();dialog=null;previewed=null;}
    private void show(AlertDialog.Builder b) {
        dismiss();
        dialog=b.create();
        dialog.getWindow().addFlags(WindowManager.LayoutParams.FLAG_SECURE);
        dialog.show();
    }
    private void toast(String msg){Toast.makeText(page,msg,Toast.LENGTH_SHORT).show();}
    boolean local(String input) {
        if (Assistant.sending || Assistant.draft!=null || !Assistant.unlocked(page)) return true;
        show(new AlertDialog.Builder(page).setTitle("仅在手机查找")
            .setItems(names,(d,i)->{
                if (!Assistant.visible || !Assistant.unlocked(page)) return;
                String query=i<=5?input.trim():"";
                if (query.length()>64 || (i==0 && query.isEmpty())) {
                    toast("请先在输入框填入简短关键词，再长按发送。");return;
                }
                if (i<=5) page.consumeLocalQuery();
                Assistant.clear();
                long turn=Assistant.screen;
                Assistant.display(turn,"正在手机上查找…",null);
                try {
                    PhoneData.answer(page.getApplicationContext(),new JSONObject().put("kind",kinds[i])
                        .put("query",query),turn,()->turn==Assistant.screen,null);
                } catch (JSONException ex) {Assistant.clear();}
            }).setNegativeButton("取消",null));
        return true;
    }
    static boolean valid(Context c,PhoneData.Result r,int index) {
        if (r==null || r!=Assistant.reading || !Assistant.visible || !Assistant.unlocked(c)
            || SystemClock.elapsedRealtime()>=Assistant.until || !PhoneData.allowed(c,r.kind)
            || index<0 || index>=r.rows.length() || "notifications".equals(r.kind)) return false;
        if ("location".equals(r.kind) && (r.rows.optJSONObject(index).optBoolean("precisePermission")!=DeviceData.precise(c)
            || !DeviceData.available(c))) return false;
        Uri file=r.files.get(index);
        if (file!=null) {
            for (UriPermission grant:PhoneData.grants(c)) if(file.equals(grant.getUri())) return true;
            return false;
        }
        return true;
    }
    void select(PhoneData.Result r) {
        if (r==null || r!=Assistant.reading) return;
        String[] rows=new String[r.rows.length()];
        for (int i=0;i<rows.length;i++) rows[i]=r.rows.optJSONObject(i).optString("display");
        if (rows.length==1) preview(r,0);
        else show(new AlertDialog.Builder(page).setTitle("选择一项").setItems(rows,(d,i)->preview(r,i))
            .setNegativeButton("取消",null));
        previewed=r;
    }
    static JSONObject packet(PhoneData.Result r,int index) throws JSONException {
        if ("notifications".equals(r.kind)) throw new JSONException("Local only");
        JSONObject data=new JSONObject(r.rows.getJSONObject(index).toString());
        String display=(String)data.remove("display");
        String id=r.ids.get(index);
        return new JSONObject().put("id",id).put("revision",1).put("source","phone")
            .put("confirmed",r.confirmations.get(index)).put("text",display)
            .put("snapshot",new JSONObject().put("v",1).put("kind",r.kind)
                .put("measured",r.measured).put("data",data));
    }
    private void preview(PhoneData.Result r,int index) {
        if (!valid(page,r,index)) {Assistant.clear();toast("结果已过期或授权已改变。");return;}
        JSONObject row=r.rows.optJSONObject(index);
        StringBuilder message=new StringBuilder(row.optString("display")).append("\n\n");
        Iterator<String> fields=row.keys();
        while (fields.hasNext()) {
            String name=fields.next();
            if ("display".equals(name)) continue;
            if (!labels.containsKey(name)) {toast("这项内容暂时不能同步。");return;}
            Object value=row.opt(name);
            if (value instanceof Boolean) value=(Boolean)value?"是":"否";
            if (Arrays.asList("at","time","begin","end").contains(name)) value=PhoneData.date(row.optLong(name));
            if (value instanceof JSONArray) value=android.text.TextUtils.join("、",strings((JSONArray)value));
            message.append(labels.get(name)).append("  ").append(value).append("\n");
        }
        message.append("\n只把这一项和时间加密存到电脑，不发送原文件。");
        AlertDialog.Builder builder=new AlertDialog.Builder(page).setTitle("保存到电脑？").setMessage(message)
            .setNegativeButton("取消",null).setPositiveButton("确认保存",(d,w)->send(r,index));
        if ("contacts".equals(r.kind)) builder.setNeutralButton("打开拨号盘",(d,w)->{
            if (valid(page,r,index)) launch(new Intent(Intent.ACTION_DIAL,Uri.fromParts("tel",row.optString("number"),null)));
        });
        if ("location".equals(r.kind)) builder.setNeutralButton("用地图查看",(d,w)->{
            if (!valid(page,r,index)) return;
            show(new AlertDialog.Builder(page).setTitle("将这次坐标交给地图应用？")
                .setMessage("不同地图的坐标可能有偏差。").setNegativeButton("取消",null)
                .setPositiveButton("打开地图",(x,y)->{
                    if (valid(page,r,index)) launch(new Intent(Intent.ACTION_VIEW,Uri.parse("geo:"+
                        row.optDouble("latitude")+","+row.optDouble("longitude")+"?z=16")));
                }));
            previewed=r;
        });
        if (r.files.get(index)!=null) builder.setNeutralButton("停止查找此文件",(d,w)->{
            if (!valid(page,r,index)) return;
            try {
                page.getContentResolver().releasePersistableUriPermission(r.files.get(index),Intent.FLAG_GRANT_READ_URI_PERMISSION);
                Assistant.clear();toast("已停止查找，原文件保留。");
            }catch(RuntimeException e){toast("请在权限页检查授权。");}
        });
        show(builder);
        previewed=r;
    }
    private static List<String> strings(JSONArray a) {
        List<String> values=new ArrayList<>();
        for(int i=0;i<a.length();i++) values.add(a.optString(i));
        return values;
    }
    private void launch(Intent action) {
        try {page.startActivity(action);}
        catch(RuntimeException e) {toast("没有可用的应用。");}
    }
    private void send(PhoneData.Result r,int index) {
        if (transferring || !valid(page,r,index)) return;
        toast("正在保存到电脑…");
        if (r.confirmations.get(index)==0) r.confirmations.set(index,System.currentTimeMillis());
        transferring=true;
        Context app=page.getApplicationContext();
        Assistant.NETWORK.execute(()->{
            String status="没有收到确认，可在本次结果里重试。";
            for(int i=0;i<3 && valid(app,r,index);i++) {
                try {
                    if(i>0) Thread.sleep(i*800L);
                    if(!valid(app,r,index)) break;
                    status=transfer(app,r,index);
                    if(status!=null) break;
                }catch(Exception ignored) {status="没有收到确认，可在本次结果里重试。";}
            }
            String text=status==null?"电脑正忙，请稍后重试。":status;
            Assistant.UI.post(()->{
                transferring=false;
                if(valid(page,r,index)) toast(text);
            });
        });
    }
    static String transfer(Context c,PhoneData.Result r,int index) throws Exception {
        if(!valid(c,r,index) || r.confirmations.get(index)<=0) return "未确认保存。";
        JSONObject item=packet(r,index);
        try(SSLSocket socket=Peer.connect(c,s->{})) {
            BufferedReader in=new BufferedReader(new InputStreamReader(socket.getInputStream(),StandardCharsets.UTF_8));
            OutputStream out=socket.getOutputStream();
            String ready=Peer.authenticate(in,out,"memory/1");
            if ("BUSY".equals(ready)) return null;
            if (!"READY memory/1".equals(ready)) return "电脑未准备好，请检查连接和记忆权限。";
            if (!valid(c,r,index)) return "授权已改变。";
            out.write((item.toString()+"\n").getBytes(StandardCharsets.UTF_8));
            out.flush();
            String ack=in.readLine(),suffix=" "+item.getString("id")+" 1";
            if (("SAVED"+suffix).equals(ack)) return "已加密存到电脑。";
            if (("EXISTS"+suffix).equals(ack)) return "电脑已有这条内容。";
            if (("DELETED"+suffix).equals(ack)) return "电脑已删除这条内容。";
            if (ack==null) throw new EOFException();
            return "电脑未确认保存，请检查版本和存储。";
        }
    }
}
