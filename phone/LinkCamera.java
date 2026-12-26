package top.xinmatrix.secretarylab;

import android.Manifest;
import android.content.pm.PackageManager;
import android.graphics.ImageFormat;
import android.hardware.Camera;
import android.os.Bundle;
import android.view.*;
import android.widget.*;
import com.google.zxing.*;
import com.google.zxing.common.HybridBinarizer;
import com.google.zxing.qrcode.QRCodeReader;
import java.util.List;

/** Local one-shot QR scanner. No camera frame or invitation is persisted. */
@SuppressWarnings("deprecation")
public class LinkCamera extends LocalPage implements SurfaceHolder.Callback {
    private SurfaceView surface;
    private TextView hint;
    private Camera camera;
    private boolean visible, working, asked;
    private long last;

    @Override protected void onCreate(Bundle state) {
        super.onCreate(state);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_SECURE);
        LinearLayout screen=new LinearLayout(this);
        screen.setFitsSystemWindows(true);
        screen.setOrientation(LinearLayout.VERTICAL);
        screen.setBackgroundColor(0xff0d0e13);
        hint=new TextView(this);
        hint.setTextSize(17);
        hint.setTextColor(0xffefedff);
        hint.setGravity(Gravity.CENTER);
        hint.setPadding(32,60,32,40);
        hint.setText(getIntent().getBooleanExtra("obs",false)?"对准电脑上的 OBS 接收码":"扫描电脑配对码，配对后自动检查版本");
        screen.addView(hint,-1,-2);
        surface=new SurfaceView(this);
        surface.getHolder().addCallback(this);
        screen.addView(surface,new LinearLayout.LayoutParams(-1,0,1));
        Button cancel=button(screen,"返回",v->finish());
        LinearLayout.LayoutParams lp=(LinearLayout.LayoutParams)cancel.getLayoutParams();
        lp.setMargins(dp(20),dp(16),dp(20),dp(20));
        setContentView(screen);
    }

    @Override protected void onResume(){super.onResume();visible=true;start();}
    @Override protected void onPause(){visible=false;release();super.onPause();}
    public void surfaceCreated(SurfaceHolder h){start();}
    public void surfaceChanged(SurfaceHolder h,int format,int w,int height){}
    public void surfaceDestroyed(SurfaceHolder h){release();}

    @Override public void onRequestPermissionsResult(int code,String[] names,int[] results) {
        super.onRequestPermissionsResult(code,names,results);
        if (results.length>0 && results[0]==PackageManager.PERMISSION_GRANTED) start();
        else hint.setText("扫描需要相机权限，可在系统设置中开启");
    }

    private void release() {
        if(camera!=null) {
            camera.setPreviewCallback(null);
            camera.release();
            camera=null;
        }
    }

    private void start() {
        if(!visible || camera!=null || !surface.getHolder().getSurface().isValid()) return;
        if(checkSelfPermission(Manifest.permission.CAMERA)!=PackageManager.PERMISSION_GRANTED) {
            if(!asked) {asked=true;requestPermissions(new String[]{Manifest.permission.CAMERA},11);}
            return;
        }
        try {
            camera=Camera.open();
            Camera.Parameters p=camera.getParameters();
            p.setPreviewFormat(ImageFormat.NV21);
            List<String> modes=p.getSupportedFocusModes();
            if(modes!=null && modes.contains(Camera.Parameters.FOCUS_MODE_CONTINUOUS_PICTURE))
                p.setFocusMode(Camera.Parameters.FOCUS_MODE_CONTINUOUS_PICTURE);
            camera.setParameters(p);
            camera.setDisplayOrientation(90);
            camera.setPreviewDisplay(surface.getHolder());
            Camera.Size size=p.getPreviewSize();
            camera.setPreviewCallback((bytes,source)->{
                long now=android.os.SystemClock.elapsedRealtime();
                if(!visible || working || now-last<350 || bytes==null) return;
                working=true;
                last=now;
                byte[] data=java.util.Arrays.copyOf(bytes,size.width*size.height);
                Assistant.NETWORK.execute(()->decode(data,size));
            });
            camera.startPreview();
        } catch (Exception ex) {release();hint.setText("相机暂不可用，请关闭其他相机应用再试");}
    }

    static String scan(byte[] image,int width,int height) throws Exception {
        LuminanceSource y=new PlanarYUVLuminanceSource(image,width,height,0,0,width,height,false);
        return new QRCodeReader().decode(new BinaryBitmap(new HybridBinarizer(y))).getText();
    }

    private void decode(byte[] data,Camera.Size size) {
        String code=null;
        try {
            code=scan(data,size.width,size.height);
        } catch (Exception ignored) {}
        String scanned=code;
        runOnUiThread(()->{
            if (!visible || scanned==null) { working=false;return; }
            if(getIntent().getBooleanExtra("obs",false)) {
                if(!scanned.startsWith("obs80 ")) {hint.setText("请扫 OBS 接收码");working=false;return;}
                release();
                setResult(RESULT_OK,new android.content.Intent().putExtra("ticket",scanned));
                finish();return;
            }
            if (!scanned.startsWith("secretary80 ") && !(scanned.startsWith("http://") && scanned.contains("#s80/"))) {
                hint.setText("请扫描电脑维护页上的新二维码");
                working=false;return;
            }
            release();
            hint.setText("正在确认电脑…");
            Assistant.NETWORK.execute(()->{
                boolean ok=false;
                try {ok=Peer.enroll(getApplicationContext(),scanned);}
                catch (Exception ignored) {}
                boolean linked=ok;
                runOnUiThread(()->{
                    if (isDestroyed() || isFinishing()) return;
                    if(linked && visible) startActivity(new android.content.Intent(this,Updater.class).putExtra("linked",true));
                    else Toast.makeText(this,linked?"已连接电脑":"连接未完成，请刷新电脑上的二维码再试",Toast.LENGTH_LONG).show();
                    finish();
                });
            });
        });
    }
}
