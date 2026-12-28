package top.xinmatrix.secretarylab;

import android.bluetooth.*;
import android.bluetooth.le.*;
import android.content.Context;
import android.os.Build;
import android.os.ParcelUuid;
import java.io.IOException;
import java.net.Socket;
import java.util.Collections;
import java.util.UUID;
import java.util.concurrent.*;
import java.util.function.Consumer;

/** One explicitly started device connection. Only the worker touches the GATT operation queue. */
final class BoardGatt extends BluetoothGattCallback implements AutoCloseable {
    static final UUID SERVICE=UUID.fromString("80800000-1f3b-489a-99a4-80c612ad73b1");
    static final UUID VOICE=UUID.fromString("80800004-1f3b-489a-99a4-80c612ad73b1");
    static final UUID CCC=UUID.fromString("00002902-0000-1000-8000-00805f9b34fb");
    private final BlockingQueue<String> events=new ArrayBlockingQueue<>(8);
    private final BlockingQueue<byte[]> input=new ArrayBlockingQueue<>(32);
    private final Consumer<String> display;
    private final Context context;
    private volatile BluetoothGatt gatt;
    private volatile BluetoothDevice found;
    private volatile BluetoothGattCharacteristic voice;
    private volatile Socket socket;
    private volatile boolean closed,completed;
    private volatile String failure;
    private volatile int mtu;
    private final ScanCallback scan=new ScanCallback(){
        @Override public void onScanResult(int type, ScanResult r) {
            if(!closed && found==null) {
                found=r.getDevice();
                event("found",0);
            }
        }
        @Override public void onScanFailed(int code) {fail("蓝牙扫描失败，请稍后再试。");}
    };
    BoardGatt(Context c,Consumer<String> ui){context=c;display=ui;}
    public void status(String text) {if(!closed) display.accept(text);}
    void track(Socket s) {
        socket=s;
        if(closed) closeSocket();
    }
    private void closeSocket(){
        try {Socket s=socket;if(s!=null)s.close();} catch(IOException ignored){}
    }
    private void fail(String why){
        if(closed || completed) return;
        failure=why;
        events.offer("failed");
        input.offer(new byte[0]);
        closeSocket();
    }
    private void event(String name,int code){
        if(code!=0 || !events.offer(name)) fail("蓝牙操作失败，请重试。");
    }
    private void await(boolean started,String name,int seconds) throws Exception {
        check();
        if(!started || !name.equals(events.poll(seconds,TimeUnit.SECONDS))) {
            check();
            throw new IOException("蓝牙连接超时，请确认主板在手机附近。");
        }
        check();
    }
    private void check() throws IOException {
        if(failure!=null) throw new IOException(failure);
        if(closed) throw new IOException("已取消");
    }
    String error(String fallback){return failure!=null?failure:fallback;}
    boolean healthy(){return !closed && failure==null;}
    @Override public void onConnectionStateChange(BluetoothGatt g,int result,int state) {
        if(state==BluetoothProfile.STATE_CONNECTED) event("connected",result);
        else if(state==BluetoothProfile.STATE_DISCONNECTED) fail("主板蓝牙已断开。");
    }
    @Override public void onMtuChanged(BluetoothGatt g,int value,int result){
        if(mtu==0) {
            mtu=value;
            event("mtu",result);
        } else if(value<87) fail("蓝牙数据包长度不足。");
    }
    @Override public void onServicesDiscovered(BluetoothGatt g,int result){event("services",result);}
    @Override public void onDescriptorWrite(BluetoothGatt g,BluetoothGattDescriptor d,int result){
        if(CCC.equals(d.getUuid())) event("subscribed",result);
    }
    @Override public void onCharacteristicWrite(BluetoothGatt g,BluetoothGattCharacteristic c,int result){
        if(c==voice) event("sent",result);
    }
    @Override public void onCharacteristicChanged(BluetoothGatt g,BluetoothGattCharacteristic c){
        if(Build.VERSION.SDK_INT<33) onCharacteristicChanged(g,c,c.getValue());
    }
    @Override public void onCharacteristicChanged(BluetoothGatt g,BluetoothGattCharacteristic c,byte[] data){
        if(c==voice && !closed && (data==null || data.length!=84 || !input.offer(data.clone())))
            fail("蓝牙接收不连续，本次已停止。");
    }
    void connect(String name) throws Exception {
        check();
        BluetoothManager manager=context.getSystemService(BluetoothManager.class);
        BluetoothAdapter adapter=manager==null?null:manager.getAdapter();
        BluetoothLeScanner scanner=adapter==null?null:adapter.getBluetoothLeScanner();
        if(scanner==null) throw new IOException("请先打开手机蓝牙。");
        status("正在查找 USB 授权的耳麦板…");
        ScanFilter filter=new ScanFilter.Builder().setServiceUuid(new ParcelUuid(SERVICE))
            .setDeviceName(name).build();
        try {
            scanner.startScan(Collections.singletonList(filter),new ScanSettings.Builder()
                .setScanMode(ScanSettings.SCAN_MODE_LOW_LATENCY).build(),scan);
            try {await(true,"found",12);}
            catch(IOException ex){throw new IOException(error("没有搜到耳麦板，请确认手机蓝牙已开、主板在附近。"));}
        } finally {scanner.stopScan(scan);}
        status("正在连接耳麦板…");
        gatt=found.connectGatt(context,false,this,BluetoothDevice.TRANSPORT_LE);
        await(gatt!=null,"connected",9);
        // Some Android stacks already report the negotiated MTU on connection.
        if(mtu==0)await(gatt.requestMtu(185),"mtu",5);
        else await(true,"mtu",5);
        if(mtu<87) throw new IOException("蓝牙数据包长度不足。");
        await(gatt.discoverServices(),"services",6);
        BluetoothGattService service=gatt.getService(SERVICE);
        voice=service==null?null:service.getCharacteristic(VOICE);
        int both=BluetoothGattCharacteristic.PROPERTY_NOTIFY|BluetoothGattCharacteristic.PROPERTY_WRITE_NO_RESPONSE;
        BluetoothGattDescriptor ccc=voice==null?null:voice.getDescriptor(CCC);
        if(ccc==null || (voice.getProperties()&both)!=both || !gatt.setCharacteristicNotification(voice,true))
            throw new IOException("找不到耳麦语音通道。");
        byte[] enable=BluetoothGattDescriptor.ENABLE_NOTIFICATION_VALUE;
        boolean ok=Build.VERSION.SDK_INT>=33 ? gatt.writeDescriptor(ccc,enable)==0 :
            ccc.setValue(enable) && gatt.writeDescriptor(ccc);
        await(ok,"subscribed",5);
        gatt.requestConnectionPriority(BluetoothGatt.CONNECTION_PRIORITY_HIGH);
        Thread.sleep(300);
        check();
    }
    public void start() throws Exception {check();input.clear();}
    public void send(byte[] p) throws Exception {
        check();
        int type=BluetoothGattCharacteristic.WRITE_TYPE_NO_RESPONSE;
        boolean ok;
        if(Build.VERSION.SDK_INT>=33) ok=gatt.writeCharacteristic(voice,p,type)==0;
        else {
            voice.setWriteType(type);
            ok=voice.setValue(p) && gatt.writeCharacteristic(voice);
        }
        await(ok,"sent",2);
    }
    public byte[] next() throws Exception {
        check();
        byte[] p=input.poll(2,TimeUnit.SECONDS);
        check();
        if(p==null) throw new IOException("没有收到主板音频，请重试。");
        return p;
    }
    void complete(){completed=true;}
    void cancel(){closed=true;closeSocket();}
    @Override public void close(){
        cancel();
        try {if(gatt!=null)gatt.disconnect();} catch(RuntimeException ignored){}
        try {if(gatt!=null)gatt.close();} catch(RuntimeException ignored){}
    }
}
