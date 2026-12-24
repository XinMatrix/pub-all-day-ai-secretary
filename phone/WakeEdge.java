package top.xinmatrix.secretarylab;

import android.animation.ValueAnimator;
import android.content.Context;
import android.graphics.*;
import android.os.SystemClock;
import android.view.View;

/** Full-window light, independent of the scrolling transcript. */
final class WakeEdge extends View {
    private final float d=getResources().getDisplayMetrics().density;
    private final Paint p=new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Path border=new Path();
    private final PathMeasure path=new PathMeasure();
    private final Matrix rotate=new Matrix();
    private final float[] at=new float[2];
    private SweepGradient ring;
    private Shader sky,spot;
    private boolean lit;
    private long start;
    private float level,from;

    WakeEdge(Context c) {
        super(c);
        setImportantForAccessibility(IMPORTANT_FOR_ACCESSIBILITY_NO);
    }

    void awake(boolean value) {
        if(value==lit) return;
        from=level;
        lit=value;
        start=SystemClock.elapsedRealtime();
        invalidate();
    }

    @Override protected void onSizeChanged(int w,int h,int oldW,int oldH) {
        if(w<=0 || h<=0) return;
        float radius=28*d;
        if(android.os.Build.VERSION.SDK_INT>=31 && getRootWindowInsets()!=null) {
            android.view.RoundedCorner corner=getRootWindowInsets().getRoundedCorner(android.view.RoundedCorner.POSITION_TOP_LEFT);
            if(corner!=null) radius=Math.max(radius,corner.getRadius());
        }
        border.reset();
        border.addRoundRect(2*d,2*d,w-2*d,h-2*d,radius,radius,Path.Direction.CW);
        path.setPath(border,true);
        ring=new SweepGradient(w*.5f,h*.5f,new int[]{0xff88fff2,0xff62acff,0xff9572ff,0xffea7aff,
            0xffff628d,0xffffaf62,0xffffe986,0xff78ffb6,0xff88fff2},null);
        sky=new LinearGradient(0,0,w,h,new int[]{0xff403474,0xff191a30,0xff132233,0xff254c60},null,Shader.TileMode.CLAMP);
        spot=new RadialGradient(0,0,62*d,0xcce7f7ff,0x00b6dfff,Shader.TileMode.CLAMP);
    }

    @Override protected void onDraw(Canvas c) {
        if(ring==null) return;
        long ms=SystemClock.elapsedRealtime()-start;
        boolean motion=ValueAnimator.areAnimatorsEnabled();
        float t=motion?Math.min(1,ms/(lit?135f:520f)):1;
        level=from+((lit?1:0)-from)*t*(2-t);
        if(level<.001f && !lit) return;
        float phase=motion?(ms%4700L)/4700f:.12f;
        p.setStyle(Paint.Style.FILL);
        p.setShader(sky);p.setAlpha((int)(level*228));
        c.drawRect(0,0,getWidth(),getHeight(),p);
        rotate.setRotate(phase*360-80,getWidth()*.5f,getHeight()*.5f);
        ring.setLocalMatrix(rotate);
        p.setShader(ring);p.setStyle(Paint.Style.STROKE);
        for(int i=10;i>0;i--) {
            p.setStrokeWidth(d*(4+i*i*.95f));
            p.setAlpha((int)(level*64/(i+1)));
            c.drawPath(border,p);
        }
        p.setStrokeWidth(3*d);p.setAlpha((int)(255*level));
        c.drawPath(border,p);
        if(path.getPosTan(path.getLength()*phase,at,null)) {
            c.save();
            c.translate(at[0],at[1]);
            p.setStyle(Paint.Style.FILL);p.setShader(spot);p.setAlpha((int)(level*164));
            c.drawCircle(0,0,62*d,p);
            p.setShader(null);p.setColor(Color.WHITE);p.setAlpha((int)(level*238));
            c.drawCircle(0,0,2.8f*d,p);
            c.restore();
        }
        if(motion && (lit || t<1) && isShown()) postInvalidateOnAnimation();
    }
}
