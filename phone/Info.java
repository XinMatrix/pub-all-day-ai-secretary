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
import android.view.*;
import android.graphics.Color;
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
    private TextView alarm,micState,noticeState,alarmState,fileState,inboxState,btState,cameraState;
    private LinearLayout group,expanded;
    private ImageView expandedArrow;
    private TextView expandedBadge;
    private static final String GREEN="#79E1AF", RED="#FF969F";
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

    private void section(String title) {
        TextView heading=label(column,title,13);
        heading.setTextColor(Color.parseColor(ACCENT));
        heading.setPadding(dp(10),dp(18),0,dp(8));
        group=card("","");
        group.setPadding(0,0,0,0);
        ((LinearLayout.LayoutParams)group.getLayoutParams()).topMargin=0;
    }

    private void mark(TextView badge,String text,String color) {
        badge.setText(text);
        badge.setTextColor(Color.parseColor(color));
        badge.setBackground(surface(color.equals(GREEN)?"#19372F":color.equals(RED)?"#3C252F":SOFT,14));
        // Text conveys the same state for screen readers and colour-blind users.
        badge.setContentDescription(text);
    }

    private TextView row(String symbol,String title,LinearLayout details,Runnable open) {
        if(group.getChildCount()>0) {
            View line=new View(this);
            line.setBackgroundColor(0x17ffffff);
            LinearLayout.LayoutParams lp=new LinearLayout.LayoutParams(-1,1);
            lp.leftMargin=dp(53);
            group.addView(line,lp);
        }
        LinearLayout bar=new LinearLayout(this);
        bar.setGravity(Gravity.CENTER_VERTICAL);
        bar.setPadding(dp(14),dp(7),dp(10),dp(7));
        bar.setMinimumHeight(dp(56));
        bar.setFocusable(true);
        bar.setBackground(new android.graphics.drawable.RippleDrawable(
            android.content.res.ColorStateList.valueOf(0x22ffffff),null,surface(INK,16)));
        group.addView(bar,-1,-2);
        ImageView image=new ImageView(this);
        image.setImageDrawable(icon(symbol,ACCENT));
        image.setScaleType(ImageView.ScaleType.FIT_XY);
        bar.addView(image,dp(25),dp(25));
        TextView name=label(bar,title,16);
        name.setPadding(dp(12),0,dp(6),0);
        name.setLayoutParams(new LinearLayout.LayoutParams(0,-2,1));
        TextView badge=label(bar,"",13);
        badge.setLayoutParams(new LinearLayout.LayoutParams(-2,-2));
        badge.setPadding(dp(10),dp(4),dp(10),dp(4));
        ImageView arrow=new ImageView(this);
        arrow.setImageDrawable(icon(details==null?"back":"more",MUTED));
        if(details==null)arrow.setRotation(180);
        LinearLayout.LayoutParams lp=new LinearLayout.LayoutParams(dp(18),dp(18));
        lp.leftMargin=dp(6);
        bar.addView(arrow,lp);
        if(details!=null) {
            details.setVisibility(View.GONE);
            group.addView(details,-1,-2);
        }
        bar.setOnClickListener(v->{
            if(open!=null){open.run();return;}
            boolean show=expanded!=details;
            if(expanded!=null){
                expanded.setVisibility(View.GONE);
                expandedArrow.setImageDrawable(icon("more",MUTED));
            }
            expanded=show?details:null;
            if(show) {
                expandedArrow=arrow;
                arrow.setImageDrawable(icon("less",ACCENT));
                details.setVisibility(View.VISIBLE);
                bar.post(()->{
                    if(expanded==details) {
                        View parent=(View)bar.getParent();
                        int y=parent.getTop()+bar.getTop();
                        if(y<scroll.getScrollY() || y+bar.getHeight()+details.getHeight()>scroll.getScrollY()+scroll.getHeight())
                            scroll.smoothScrollTo(0,Math.max(0,y-dp(8)));
                    }
                });
            }
        });
        return badge;
    }

    private LinearLayout expand(String symbol,String title,String hint) {
        LinearLayout details=new LinearLayout(this);
        details.setOrientation(LinearLayout.VERTICAL);
        details.setPadding(dp(14),0,dp(14),dp(15));
        expandedBadge=row(symbol,title,details,null);
        if(!hint.isEmpty())label(details,hint,14);
        return details;
    }

    @Override protected void onCreate(Bundle state) {
        super.onCreate(state);
        label(column,"管理权限",26);
        section("系统权限");
        micState=row("mic","麦克风",null,this::settings);
        noticeState=row("bell","本机通知",null,()->{
            if (Build.VERSION.SDK_INT>=33 && !Preflight.granted(this,Manifest.permission.POST_NOTIFICATIONS))
                requestPermissions(new String[]{Manifest.permission.POST_NOTIFICATIONS},82);
            else launch(new Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS)
                .putExtra(Settings.EXTRA_APP_PACKAGE,getPackageName()),-1);
        });
        permission(CONTACTS,"通讯录","按姓名或号码片段查找。结果只在解锁后的本机显示。");
        permission(CALENDAR,"日历","可查询近期日程。提前提醒只在手机上查看开始时间，省电模式可能导致延迟。");
        permission(LOCATION,"位置","仅在前台主动查询，最多等约 10 秒。可只允许大致位置。");
        cameraState=row("camera","相机",null,this::settings);
        if(Build.VERSION.SDK_INT>=31) btState=row("bluetooth","蓝牙耳麦",null,this::settings);
        if(Build.VERSION.SDK_INT>=31) alarmState=row("clock","精确提醒",null,()->
            launch(new Intent(Settings.ACTION_REQUEST_SCHEDULE_EXACT_ALARM,Uri.parse("package:"+getPackageName())),-1));
        section("指定范围");
        inboxState=row("bell","其他应用的通知",null,()->open(Inbox.class));
        LinearLayout box=expand("folder","文件与相册","只查看所选文件的名称、类型和大小，最多 64 个。");
        fileState=expandedBadge;
        documents=label(box,"",15);
        button(box,"选择允许查找的文件",v->launch(new Intent(Intent.ACTION_OPEN_DOCUMENT)
            .addCategory(Intent.CATEGORY_OPENABLE).setType("*/*").putExtra(Intent.EXTRA_ALLOW_MULTIPLE,true)
            .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION|Intent.FLAG_GRANT_PERSISTABLE_URI_PERMISSION),DOCUMENTS));
        button(box,"停止查找全部文件",v->{
            int left=PhoneData.forget(this);
            refreshGrants();
            documents.setText(left==0?"已停止查找，原文件保留。":"仍有 "+left+" 个授权，请重试。");
        });
        section("单次操作");
        row("link","通过 Wi-Fi 传到电脑",null,()->open(ObsUpload.class));
        box=expand("camera","临时查看照片或视频","只看所选文件的类型和大小。");
        media(box, PHOTO, "选择一张照片");
        media(box, VIDEO, "选择一个视频");

        box = expand("clock","下一次闹钟", "仅显示系统报告的下一次时间，不修改或取消闹钟。");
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
        box=expand("person","选择一位联系人","只查看你选中的姓名和号码。");
        button(box,"选择一个号码",v -> launch(new Intent(Intent.ACTION_PICK,
            ContactsContract.CommonDataKinds.Phone.CONTENT_URI),PERSON));
        person=label(box,"未选择",15);
        savePerson=button(box,"记下来",v -> draft("contact",contactDraft));
        savePerson.setVisibility(View.GONE);
        section("授权设置");
        row("gear","打开系统设置",null,this::settings);
        row("retry","下次发送前重新询问",null,()->prompt("retry","下次重新询问？")
            .setMessage("清除本机记住的聆听和整理偏好，下次开始聆听前重新确认。系统权限不变。")
            .setNegativeButton("取消",null).setPositiveButton("确认",(d,w)->{
                getSharedPreferences("choices",MODE_PRIVATE).edit().clear().apply();
                Toast.makeText(this,"下次会重新询问",Toast.LENGTH_SHORT).show();
            }).show());
    }

    private void grant(TextView badge,boolean granted){
        mark(badge,granted?"已授权":"未授权",granted?GREEN:RED);
    }

    private void refreshGrants() {
        int count=PhoneData.grants(this).size();
        documents.setText("已允许查找 "+count+" 个文件");
        mark(fileState,count==0?"未选择":count+" 个",count==0?INK:GREEN);
        grant(micState,Preflight.granted(this,Manifest.permission.RECORD_AUDIO));
        grant(cameraState,Preflight.granted(this,Manifest.permission.CAMERA));
        if(btState!=null)grant(btState,Headset.granted(this));
        if(alarmState!=null)grant(alarmState,Reminder.precise(this));
        NotificationManager nm=getSystemService(NotificationManager.class);
        if(!nm.areNotificationsEnabled()) mark(noticeState,"已关闭",RED);
        else if(!Preflight.notifications(this,"mic") || !Preflight.notifications(this,"remind"))
            mark(noticeState,"部分开启",INK);
        else mark(noticeState,"已开启",GREEN);
        if(Build.VERSION.SDK_INT<27) mark(inboxState,"不支持",INK);
        else if(!Inbox.authorized(this)) grant(inboxState,false);
        else {
            int n=Inbox.sources(this).size();
            mark(inboxState,n==0?"已授权":n+" 个",GREEN);
        }
        for(int code=CONTACTS;code<=LOCATION;code++)grant(status[code-CONTACTS],allowed(code));
        if(allowed(LOCATION))mark(status[LOCATION-CONTACTS],DeviceData.precise(this)?"精确":"大致",GREEN);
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
        LinearLayout box=expand(code==CONTACTS?"person":code==CALENDAR?"calendar":"pin",title,purpose);
        status[code-CONTACTS]=expandedBadge;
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
        refreshGrants();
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
        refreshGrants();
        for (int i = CONTACTS; i <= LOCATION; i++) {
            if (!allowed(i) && !result[i - PHOTO].getText().toString().startsWith("未授权"))
                result[i - PHOTO].setText("尚未查询");
        }
        if (!allowed(CALENDAR)) events.removeAllViews();
        if (!allowed(LOCATION)) save[LOCATION-PHOTO].setVisibility(View.GONE);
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
