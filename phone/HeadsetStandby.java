package top.xinmatrix.secretarylab;

import android.content.Context;
import android.os.SystemClock;
import java.io.*;
import java.nio.charset.StandardCharsets;
import javax.net.ssl.SSLSocket;

/** Single idle link, claimed by Mic or by the explicit foreground level test. */
final class HeadsetStandby {
    private static Link pending;
    private static volatile String problem="";
    private static volatile long retryAt;
    private static int retries;
    static synchronized boolean ready(){return pending!=null && pending.ready && pending.radio.healthy();}
    static synchronized boolean busy(){return pending!=null && !ready();}
    static synchronized String status(){
        return pending!=null?pending.stage:problem;
    }
    static synchronized void connect(Context context,boolean manual){
        if(pending!=null || Mic.active)return;
        if(manual)retries=0;
        else if(retries>2 || SystemClock.elapsedRealtime()<retryAt)return;
        problem="";
        Link link=new Link(context.getApplicationContext());
        pending=link;
        new Thread(link,"earpiece-standby").start();
    }
    static synchronized Link take(){
        if(!ready())return null;
        Link link=pending;
        pending=null;
        link.claimed=true;
        retries=0;
        return link;
    }
    static synchronized void release(){
        Link link=pending;
        pending=null;
        problem="";
        retries=0;
        retryAt=0;
        if(link!=null){
            link.cancelled=true;
            new Thread(link.radio::close,"standby-close").start();
        }
    }

    static final class Link implements Runnable {
        final Context app;
        final BoardGatt radio;
        BufferedReader in;
        OutputStream out;
        volatile boolean ready,cancelled,claimed;
        volatile String stage="正在连接电脑…";
        Link(Context context){
            app=context;
            radio=new BoardGatt(app,text->stage=text);
        }
        private void open()throws Exception{
            SSLSocket socket=Peer.connect(app,radio::track);
            socket.setSoTimeout(12000);
            in=new BufferedReader(new InputStreamReader(socket.getInputStream(),StandardCharsets.US_ASCII));
            out=socket.getOutputStream();
            stage="正在检查主板 USB…";
            String reply=Peer.authenticate(in,out,"headset-link/1");
            if("BUSY".equals(reply))throw new IOException("上一次连接还在关闭，请稍等。");
            if("OFF".equals(reply))throw new IOException("电脑未启用耳麦中继。");
            if("ERR BOARD".equals(reply))throw new IOException("电脑没能打开主板，请检查 USB 连接和串口占用。");
            if(reply==null || !reply.matches("BOARD XM80[0-9A-F]{4}"))
                throw new IOException("电脑未确认连接，请检查配对及后台版本。");
            radio.connect(reply.substring(6));
            stage="正在确认蓝牙连接…";
            pulse();
        }
        // Once claimed, wait for any in-flight READY response before handing
        // the exact same streams to the capture worker. Never block the UI.
        synchronized void handoff()throws IOException{
            if(!claimed || cancelled || !radio.healthy())throw new IOException("耳麦待机连接已断开。");
        }
        private synchronized void pulse()throws IOException{
            if(claimed || cancelled)return;
            out.write('P');out.flush();
            if(!"READY".equals(in.readLine()))throw new IOException("电脑未确认耳麦待机，请检查后台版本和主板连接。");
        }
        public void run(){
            String error="未能连接电脑，请检查手机网络和电脑后台。";
            try {
                open();
                synchronized(HeadsetStandby.class){
                    if(cancelled || pending!=this)return;
                    stage="已连接耳麦";
                    ready=true;
                    retries=0;
                }
                long next=SystemClock.elapsedRealtime()+12000;
                while(!cancelled && !claimed){
                    Thread.sleep(250);
                    if(!radio.healthy())throw new IOException("耳麦蓝牙已断开。");
                    if(SystemClock.elapsedRealtime()>=next){
                        pulse();
                        next=SystemClock.elapsedRealtime()+12000;
                    }
                }
            }catch(SecurityException e){error="需要允许查找并连接附近设备。";}
             catch(java.net.SocketTimeoutException e){error=stage+" 等待超时。";}
             catch(java.net.SocketException | javax.net.ssl.SSLException e){error="电脑连接中断，请检查网络。";}
             catch(IOException e){if(e.getMessage()!=null && e.getMessage().matches(".*[\\u4e00-\\u9fff].*"))error=e.getMessage();}
             catch(Exception | LinkageError ignored){}
            finally{
                synchronized(HeadsetStandby.class){
                    if(pending==this){
                        pending=null;
                        problem=radio.error(error);
                        retryAt=SystemClock.elapsedRealtime()+(++retries==1?2200:5500);
                    }
                }
                if(!claimed)radio.close();
            }
        }
    }
}
