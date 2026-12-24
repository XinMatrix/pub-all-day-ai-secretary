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
    private final Path trail=new Path();
    private final Paint halo=new Paint(Paint.ANTI_ALIAS_FLAG);
    private final float[] at=new float[2];
    private final SweepGradient[] rings=new SweepGradient[120];
    private Shader sky,spot;
    private boolean lit;
    private long start,flowStart;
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
        if(lit) flowStart=start;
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
        // Distinct shaders also animate on renderers that cache a shader's local matrix.
        int[] palette={0xff46ffe9,0xff389fff,0xff8b50ff,0xffff50eb,
                       0xffff426d,0xffff9829,0xffffed57,0xff43ff97};
        for(int frame=0;frame<rings.length;frame++) {
            int[] colors=new int[palette.length+1];
            float offset=frame*palette.length/(float)rings.length;
            for(int i=0;i<palette.length;i++) {
                float pos=i+palette.length-offset;
                int index=(int)pos;
                colors[i]=Color.argb(1f,
                    mix(palette,index,pos-index,16),mix(palette,index,pos-index,8),mix(palette,index,pos-index,0));
            }
            colors[palette.length]=colors[0];
            rings[frame]=new SweepGradient(w*.5f,h*.5f,colors,null);
        }
        halo.setStyle(Paint.Style.STROKE);
        halo.setStrokeCap(Paint.Cap.ROUND);
        halo.setColor(Color.WHITE);
        sky=new LinearGradient(0,0,w,h,new int[]{0xff403474,0xff191a30,0xff132233,0xff254c60},null,Shader.TileMode.CLAMP);
        spot=new RadialGradient(0,0,62*d,0xcce7f7ff,0x00b6dfff,Shader.TileMode.CLAMP);
    }

    private static float mix(int[] colors,int i,float f,int shift) {
        int a=(colors[i%colors.length]>>shift)&255;
        int b=(colors[(i+1)%colors.length]>>shift)&255;
        return (a+(b-a)*f)/255f;
    }

    @Override protected void onWindowVisibilityChanged(int visibility) {
        super.onWindowVisibilityChanged(visibility);
        if(visibility==VISIBLE && lit) invalidate();
    }

    @Override protected void onDraw(Canvas c) {
        if(rings[0]==null || (!lit && level==0)) return;
        long ms=SystemClock.elapsedRealtime()-start;
        boolean motion=ValueAnimator.areAnimatorsEnabled();
        float t=motion?Math.min(1,ms/(lit?135f:520f)):1;
        level=from+((lit?1:0)-from)*t*(2-t);
        if(level<.001f && !lit) return;
        long elapsed=SystemClock.elapsedRealtime()-flowStart;
        float phase=(elapsed%3200L)/3200f;
        p.setStyle(Paint.Style.FILL);
        p.setShader(sky);p.setAlpha((int)(level*228));
        c.drawRect(0,0,getWidth(),getHeight(),p);
        p.setShader(rings[(int)(phase*rings.length)]);p.setStyle(Paint.Style.STROKE);
        for(int i=8;i>0;i--) {
            p.setStrokeWidth(d*(4+i*i*.95f));
            p.setAlpha((int)(level*64/(i+1)));
            c.drawPath(border,p);
        }
        p.setStrokeWidth(4*d);p.setAlpha((int)(255*level));
        c.drawPath(border,p);
        float length=path.getLength();
        float head=length*((elapsed%2600L)/2600f);
        for(int i=0;i<12;i++) {
            float end=(head+length-i*length*.009f)%length;
            float begin=end-length*.009f;
            trail.rewind();
            if(begin<0) path.getSegment(begin+length,length,trail,true);
            path.getSegment(Math.max(0,begin),end,trail,true);
            halo.setStrokeWidth(d*(4.8f-i*.24f));
            halo.setAlpha((int)(level*(210-i*16)));
            c.drawPath(trail,halo);
        }
        if(path.getPosTan(head,at,null)) {
            c.save();
            c.translate(at[0],at[1]);
            p.setStyle(Paint.Style.FILL);p.setShader(spot);p.setAlpha((int)(level*164));
            c.drawCircle(0,0,62*d,p);
            p.setShader(null);p.setColor(Color.WHITE);p.setAlpha((int)(level*238));
            c.drawCircle(0,0,2.8f*d,p);
            c.restore();
        }
        // The edge is a live listening indicator, even with window animations off.
        if((lit || t<1) && isShown() && getWindowVisibility()==VISIBLE)
            postInvalidateDelayed(motion?24:60);
    }
}
