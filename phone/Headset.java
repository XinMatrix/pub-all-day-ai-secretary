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

/** A separate, foreground-only board path. Never opens Android's microphone. */
public final class Headset extends LocalPage {
    private TextView state,level;
    private Button ask,check,stop;
    private SeekBar gain;
    private Thread worker;
    private BoardGatt active;
    private boolean permissionPending;

    @Override protected void onCreate(Bundle bundle) {
        super.onCreate(bundle);
        label(column,"耳麦中继",26);
        label(column,"手机通过蓝牙连接耳麦板。测试期间主板需用 USB 连着电脑，手机可用移动网络。",14);
        LinearLayout box=card("单次问答","只使用耳麦板的线麦。看到提示前请保持安静。");
        state=label(box,"等待开始",18);
        label(box,"看到「现在说话」后，用「马斯克」开头，在 4 秒内说完问题。",14);
        ask=button(box,"开始问答",v->begin(true));
        tint(ask,ACCENT,DARK);
        stop=button(box,"停止",v->cancel());
        check=button(box,"只检查连接",v->begin(false));
        label(box,"检查连接不会开麦。问答会把 4 秒语音交给云端识别，按量计费。返回或锁屏会停止中继，已提交的请求无法撤回。",13);
        LinearLayout audio=card("耳机音量","仅调节这条问答通道，硬件保持原档。");
        level=label(audio,"",16);
        gain=new SeekBar(this);
        gain.setMax(32);
        audio.addView(gain,-1,dp(48));
        gain.setOnSeekBarChangeListener(new SeekBar.OnSeekBarChangeListener(){
            public void onStartTrackingTouch(SeekBar v){}
            public void onStopTrackingTouch(SeekBar v){}
            public void onProgressChanged(SeekBar v,int value,boolean user){
                level.setText("软件增幅  "+(value>12?"+":"")+(value-12)+" dB");
                if(user) getSharedPreferences("headset",0).edit().putInt("gain",value-12).apply();
            }
        });
        gain.setProgress(getSharedPreferences("headset",0).getInt("gain",-12)+12);
        if(level.length()==0) level.setText("软件增幅  −12 dB");
        busy(false);
    }
    private void busy(boolean running) {
        ask.setEnabled(!running);check.setEnabled(!running);gain.setEnabled(!running);
        stop.setVisibility(running?android.view.View.VISIBLE:android.view.View.GONE);
        if(running)getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        else getWindow().clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
    }
    private String[] permissions(){
        return Build.VERSION.SDK_INT>=31 ?
            new String[]{Manifest.permission.BLUETOOTH_SCAN,Manifest.permission.BLUETOOTH_CONNECT} :
            new String[]{Manifest.permission.ACCESS_FINE_LOCATION};
    }
    private boolean granted(){
        for(String p:permissions())if(checkSelfPermission(p)!=PackageManager.PERMISSION_GRANTED)return false;
        return true;
    }
    @Override public void onRequestPermissionsResult(int id,String[] names,int[] grants) {
        super.onRequestPermissionsResult(id,names,grants);
        if(id==80){
            permissionPending=false;
            state.setText(granted()?"已授权，请选择检查连接或开始问答。":"未获得蓝牙扫描权限，本次未启动。");
        }
    }
    private void begin(boolean speak){
        if(worker!=null || permissionPending)return;
        if(Mic.active || Mic.capturing || Mic.reconnecting){state.setText("请先结束手机聆听。");return;}
        if(!granted()){
            permissionPending=true;
            requestPermissions(permissions(),80);
            return;
        }
        int db=gain.getProgress()-12;
        busy(true);
        state.setText("正在连接电脑…");
        active=new BoardGatt(this,text->{
            Thread owner=Thread.currentThread();
            runOnUiThread(()->{if(worker==owner && active!=null)state.setText(text);});
        });
        BoardGatt board=active;
        worker=new Thread(()->run(board,speak,db),"xm80-ble");
        worker.start();
    }
    private void run(BoardGatt board,boolean speak,int db){
        String message;
        try(BoardGatt owned=board; SSLSocket socket=Peer.connect(this,board::track)) {
            socket.setSoTimeout(15000);
            BufferedReader in=new BufferedReader(new InputStreamReader(socket.getInputStream(),StandardCharsets.US_ASCII));
            OutputStream out=socket.getOutputStream();
            String response=Peer.authenticate(in,out,speak?"headset/1":"headset-check/1");
            if("BUSY".equals(response)) throw new IOException("电脑正在处理其他语音，请稍后再试。");
            if("OFF".equals(response)) throw new IOException("电脑尚未启用耳麦中继。");
            if("ERR BOARD".equals(response)) throw new IOException("请检查电脑 USB 连接，确保没有其他自测占用主板。");
            if(response==null || !response.matches("BOARD XM80[0-9A-F]{4}"))
                throw new IOException("请确认已连接配套版本的电脑后台。");
            board.connect(response.substring(6));
            out.write((speak?db+12:0));
            out.flush();
            if(speak) {
                board.status("已连接，请先保持安静…");
                socket.setSoTimeout(55000);
                BoardWire.ask(board,in,out);
                message="问答完成 · 主板已确认接收回答";
            } else {
                if(!"DONE".equals(in.readLine()))throw new IOException("电脑未确认蓝牙连接。");
                message="手机、电脑和主板已连接 · 未开麦";
            }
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
