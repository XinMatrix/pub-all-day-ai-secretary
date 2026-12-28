package top.xinmatrix.secretarylab;

import android.Manifest;
import android.content.pm.PackageManager;
import android.os.Build;
import android.os.Bundle;
import android.view.WindowManager;
import android.widget.*;
import java.io.*;
import java.net.SocketException;
import java.net.SocketTimeoutException;
import java.nio.charset.StandardCharsets;
import javax.net.ssl.SSLSocket;

/** Select an audio device without starting capture. */
public final class Headset extends LocalPage {
    private TextView state;
    private Button ask,check,stop;
    private SeekBar gain,input;
    private Thread worker;
    private BoardGatt active;
    private boolean permissionPending;

    @Override protected void onCreate(Bundle bundle) {
        super.onCreate(bundle);
        label(column,"耳麦中继",26);
        label(column,"主板通过蓝牙连接手机，测试时用 USB 连着电脑。",14);
        LinearLayout box=card("收音和播放设备","耳麦由应用直接连接，可能不会显示在系统耳机列表。点主页「开始聆听」或初始设置里的「测试」才会打开耳麦。");
        state=label(box,HeadsetStandby.ready()?"蓝牙耳麦已连接，未开麦":"选择设备不会开麦",16);
        ask=button(box,"使用蓝牙耳麦板",v->begin(true));
        tint(ask,ACCENT,DARK);
        stop=button(box,"停止",v->cancel());
        check=button(box,"只检查连接",v->begin(false));
        button(box,"使用手机麦克风和扬声器",v->choose(false));
        LinearLayout audio=card("耳机音量","调节双响和回答的音量。请从低音量开始。");
        gain=slider(this,audio,"gain",-12,20,-12);
        LinearLayout capture=card("麦克风收音","小声时自动放大，靠近说话时减少增益。调高上限也可能放大环境声。");
        input=slider(this,capture,"micGain",0,18,HeadsetInput.DEFAULT_DB);
        busy(false);
    }
    static SeekBar slider(LocalPage page,LinearLayout box,String key,int min,int max,int initial){
        final TextView level=page.label(box,"",16);
        SeekBar bar=new SeekBar(page);
        android.content.res.ColorStateList color=android.content.res.ColorStateList.valueOf(android.graphics.Color.parseColor(ACCENT));
        bar.setProgressTintList(color);
        bar.setThumbTintList(color);
        bar.setMax(max-min);
        box.addView(bar,-1,page.dp(48));
        boolean mic="micGain".equals(key);
        bar.setContentDescription(mic?"麦克风自动增益上限":"耳机音量");
        SeekBar.OnSeekBarChangeListener change=new SeekBar.OnSeekBarChangeListener(){
            public void onStartTrackingTouch(SeekBar v){}
            public void onStopTrackingTouch(SeekBar v){}
            public void onProgressChanged(SeekBar v,int value,boolean user){
                int db=value+min;
                level.setText(mic && db==0?"自动增益已关闭":(mic?"自动增益上限  ":"播放增益  ")+(db>0?"+":"")+db+" dB");
                if(user) page.getSharedPreferences("headset",0).edit().putInt(key,db).apply();
            }
        };
        bar.setProgress(page.getSharedPreferences("headset",0).getInt(key,initial)-min);
        change.onProgressChanged(bar,bar.getProgress(),false);
        bar.setOnSeekBarChangeListener(change);
        return bar;
    }
    private void busy(boolean running) {
        ask.setEnabled(!running);check.setEnabled(!running);gain.setEnabled(!running);input.setEnabled(!running);
        stop.setVisibility(running?android.view.View.VISIBLE:android.view.View.GONE);
        if(running)getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        else getWindow().clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
    }
    private void choose(boolean headset){
        setResult(RESULT_OK,new android.content.Intent().putExtra("headset",headset));
        finish();
    }
    static String[] permissions(){
        return Build.VERSION.SDK_INT>=31 ?
            new String[]{Manifest.permission.BLUETOOTH_SCAN,Manifest.permission.BLUETOOTH_CONNECT} :
            new String[]{Manifest.permission.ACCESS_FINE_LOCATION};
    }
    static boolean granted(android.content.Context context){
        for(String p:permissions())if(context.checkSelfPermission(p)!=PackageManager.PERMISSION_GRANTED)return false;
        return true;
    }
    @Override public void onRequestPermissionsResult(int id,String[] names,int[] grants) {
        super.onRequestPermissionsResult(id,names,grants);
        if(id==80){
            permissionPending=false;
            state.setText(granted(this)?"已授权，请选择耳麦板或检查连接。":"未获得蓝牙扫描权限，本次未启动。");
        }
    }
    private void begin(boolean speak){
        if(worker!=null || permissionPending)return;
        if(!speak && (HeadsetStandby.ready() || HeadsetStandby.busy())){
            state.setText(HeadsetStandby.status());return;
        }
        if(Mic.active || Mic.capturing || Mic.reconnecting){state.setText("请先结束手机聆听。");return;}
        if(!granted(this)){
            permissionPending=true;
            requestPermissions(permissions(),80);
            return;
        }
        if(speak){choose(true);return;}
        busy(true);
        state.setText("正在连接电脑…");
        active=new BoardGatt(this,text->{
            Thread owner=Thread.currentThread();
            runOnUiThread(()->{if(worker==owner && active!=null)state.setText(text);});
        });
        BoardGatt board=active;
        worker=new Thread(()->run(board),"xm80-ble");
        worker.start();
    }
    private void run(BoardGatt board){
        String message;
        try(BoardGatt owned=board; SSLSocket socket=Peer.connect(this,board::track)) {
            socket.setSoTimeout(15000);
            BufferedReader in=new BufferedReader(new InputStreamReader(socket.getInputStream(),StandardCharsets.US_ASCII));
            OutputStream out=socket.getOutputStream();
            String response=Peer.authenticate(in,out,"headset-check/1");
            if("BUSY".equals(response)) throw new IOException("电脑正在处理其他语音，请稍后再试。");
            if("OFF".equals(response)) throw new IOException("电脑尚未启用耳麦中继。");
            if("ERR BOARD".equals(response)) throw new IOException("请检查电脑 USB 连接，确保没有其他自测占用主板。");
            if(response==null || !response.matches("BOARD XM80[0-9A-F]{4}"))
                throw new IOException("请确认已连接配套版本的电脑后台。");
            board.connect(response.substring(6));
            out.write(0);
            out.flush();
            if(!"DONE".equals(in.readLine()))throw new IOException("电脑未确认蓝牙连接。");
            message="手机、电脑和主板已连接 · 未开麦";
            board.complete();
            out.write('D');
            out.flush();
        } catch(SocketTimeoutException e){message="等待电脑超时，未自动重试。";}
          catch(SocketException | javax.net.ssl.SSLException e){message="连接中断，请检查网络与电脑后台。";}
          catch(EOFException e){message="电脑连接已断开。";}
          catch(IOException e){message=e.getMessage();}
          catch(Exception e){message="中继已停止，请检查蓝牙权限和网络。";}
        String result=board.error(message);
        Thread owner=Thread.currentThread();
        runOnUiThread(()->{
            if(worker!=owner)return;
            if(active!=null)state.setText(result);
            active=null;worker=null;busy(false);
        });
    }
    private void cancel(){
        if(active!=null){
            active.cancel();active=null;
            worker.interrupt();
            state.setText("已停止");
        }
    }
    @Override protected void onStop(){cancel();super.onStop();}
}
