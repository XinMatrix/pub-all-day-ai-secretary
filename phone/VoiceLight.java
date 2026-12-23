package top.xinmatrix.secretarylab;

import android.content.Context;
import android.graphics.*;
import android.os.SystemClock;
import android.view.View;

/** A stack of curved, translucent ribbons. No audio is sampled by this view. */
final class VoiceLight extends View {
    private final Paint brush=new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Path thread=new Path();
    private Shader mist,core,silk;
    private boolean active;
    private float radius;

    VoiceLight(Context context) {
        super(context);
        setImportantForAccessibility(IMPORTANT_FOR_ACCESSIBILITY_NO);
    }

    void listening(boolean value) {
        if (active!=value) {active=value;invalidate();}
    }

    @Override protected void onSizeChanged(int w,int h,int oldW,int oldH) {
        radius=Math.min(w*.32f,h*.34f);
        mist=new RadialGradient(0,0,1.52f,0x646857cc,0x000c0d12,Shader.TileMode.CLAMP);
        core=new RadialGradient(-.28f,-.45f,1.55f,
            new int[]{0xff785fe2,0xff49368b,0xff241f51,0xff70a5d7},
            new float[]{0,.38f,.78f,1},Shader.TileMode.CLAMP);
        silk=new LinearGradient(-.96f,-.35f,.97f,.38f,new int[]{
            0xff78ede8,0xff95c7ff,0xffd5c4ff,0xffb189ff,0xfffaafed},
            null,Shader.TileMode.CLAMP);
    }

    @Override protected void onDraw(Canvas canvas) {
        super.onDraw(canvas);
        if (radius<=0) return;
        float t=active?SystemClock.elapsedRealtime()/790f:0;
        canvas.save();
        canvas.translate(getWidth()/2f,getHeight()/2f);
        float r=radius*(active?1f+.035f*(float)Math.sin(2*t):1);
        canvas.scale(r,r);
        brush.setStyle(Paint.Style.FILL);
        brush.setShader(mist);brush.setAlpha(255);canvas.drawCircle(0,0,1.52f,brush);
        brush.setShader(core);canvas.drawCircle(0,0,.91f,brush);
        brush.setStyle(Paint.Style.STROKE);
        brush.setShader(silk);
        for(int layer=0;layer<3;layer++){
            canvas.save();
            canvas.rotate(layer==0?-21:layer==1?28:-9);
            int bands=layer==2?47:35;
            float drift=.08f*(float)Math.sin(t+layer);
            for(int j=0;j<=bands;j++){
                float v=2f*j/bands-1f;
                float edge=v*v;
                float k=layer==2?.49f:.83f;
                float a=k*v;
                float x=(float)Math.sqrt(1-a*a);
                float bend=(layer==1?-.82f:.89f)*(1-edge)+drift;
                thread.reset();
                thread.moveTo(-x,a);
                thread.cubicTo(-x*.4f,a+bend,x*.28f,a-bend*1.35f,x,a);
                brush.setAlpha((int)((layer==2?64:30)+(layer==2?100:80)*edge));
                brush.setStrokeWidth(layer==2?.012f:.010f);
                canvas.drawPath(thread,brush);
            }
            canvas.restore();
        }
        for(int ring=0;ring<22;ring++) {
            float k=ring/21f;
            float swell=.12f*(float)Math.sin(t*.6f);
            canvas.save();
            canvas.rotate(-35+k*70);
            brush.setStrokeWidth(.0075f);
            brush.setAlpha((int)(52+60*k));
            canvas.drawOval(-1.008f,-.89f-swell*k*.4f,1.008f,.89f+swell*k*.4f,brush);
            canvas.restore();
        }
        canvas.restore();
        if (active && isShown()) postInvalidateDelayed(65);
    }
}
