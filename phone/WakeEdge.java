package top.xinmatrix.secretarylab;

import android.animation.ValueAnimator;
import android.content.Context;
import android.graphics.*;
import android.os.SystemClock;
import android.view.View;

/** A single animated stroke. Leave the rest of the window untouched. */
final class WakeEdge extends View {
    private final float d=getResources().getDisplayMetrics().density;
    private final Paint p=new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Path border=new Path();
    private final SweepGradient[] rings=new SweepGradient[120];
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
        p.setShader(rings[(int)(phase*rings.length)]);p.setStyle(Paint.Style.STROKE);
        p.setStrokeWidth(4*d);p.setAlpha((int)(255*level));
        c.drawPath(border,p);
        // The edge is a live listening indicator, even with window animations off.
        if((lit || t<1) && isShown() && getWindowVisibility()==VISIBLE)
            postInvalidateDelayed(motion?24:60);
    }
}
