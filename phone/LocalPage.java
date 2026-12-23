package top.xinmatrix.secretarylab;

import android.app.Activity;
import android.content.Intent;
import android.graphics.*;
import android.graphics.drawable.*;
import android.os.Bundle;
import android.view.*;
import android.widget.*;

abstract class LocalPage extends Activity {
    LinearLayout column;
    ScrollView scroll;
    static final String BG="#0D0E13", PANEL="#1B1D25", SOFT="#272934", INK="#F4F4FA",
        MUTED="#ADB1C1", ACCENT="#C4B6FF", DARK="#19152D";

    @Override protected void onCreate(Bundle state) {
        super.onCreate(state);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_SECURE);
        getWindow().setStatusBarColor(Color.parseColor(BG));
        getWindow().setNavigationBarColor(Color.parseColor(BG));
        scroll = new ScrollView(this);
        scroll.setFitsSystemWindows(true);
        scroll.setFillViewport(true);
        scroll.setVerticalScrollBarEnabled(false);
        scroll.setBackgroundColor(Color.parseColor(BG));
        column = new LinearLayout(this);
        column.setOrientation(LinearLayout.VERTICAL);
        column.setPadding(dp(21),dp(12),dp(21),dp(24));
        scroll.addView(column);
        setContentView(scroll);
        if (!(this instanceof Main)) {
            TextView back=label(column,"  返回",16);
            back.setCompoundDrawablesWithIntrinsicBounds(icon("back",INK),null,null,null);
            back.setMinHeight(dp(48));
            back.setGravity(Gravity.CENTER_VERTICAL);
            back.setOnClickListener(v -> finish());
        }
    }

    void open(Class<?> page) { startActivity(new Intent(this,page)); }
    int dp(int n) { return Math.round(n * getResources().getDisplayMetrics().density); }

    GradientDrawable surface(String color,int radius) {
        GradientDrawable bg=new GradientDrawable();
        bg.setColor(Color.parseColor(color));
        bg.setCornerRadius(dp(radius));
        return bg;
    }

    LinearLayout card(String title,String hint) {
        LinearLayout box=new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setPadding(dp(16),dp(12),dp(16),dp(16));
        box.setBackground(surface(PANEL,20));
        LinearLayout.LayoutParams p=new LinearLayout.LayoutParams(-1,-2);
        p.topMargin=dp(12);
        column.addView(box,p);
        if (!title.isEmpty()) label(box,title,18);
        if (!hint.isEmpty()) label(box,hint,14);
        return box;
    }

    TextView label(LinearLayout parent,String text,int size) {
        TextView view=new TextView(this);
        view.setText(text);
        view.setTextSize(size);
        view.setPadding(0,dp(5),0,dp(5));
        view.setLineSpacing(dp(2),1);
        view.setTextColor(Color.parseColor(size<=14 ? MUTED : INK));
        if (size>=18) view.setTypeface(Typeface.create("sans-serif-medium",Typeface.NORMAL));
        parent.addView(view,-1,-2);
        return view;
    }

    void tint(Button b,String color,String ink) {
        b.setTextColor(Color.parseColor(ink));
        b.setStateListAnimator(null);
        b.setBackground(new RippleDrawable(android.content.res.ColorStateList.valueOf(0x22ffffff),
            surface(color,16),null));
    }

    Button button(LinearLayout parent,String title,View.OnClickListener action) {
        Button b=new Button(this);
        b.setText(title);
        b.setAllCaps(false);
        b.setTextSize(15);
        tint(b,SOFT,ACCENT);
        b.setMinHeight(dp(48));
        b.setPadding(dp(10),dp(8),dp(10),dp(8));
        b.setOnClickListener(action);
        LinearLayout.LayoutParams p=new LinearLayout.LayoutParams(-1,-2);
        p.topMargin=dp(7);
        parent.addView(b,p);
        return b;
    }

    Drawable icon(String kind,String color) {
        return new Drawable() {
            public int getIntrinsicWidth(){ return dp(22); }
            public int getIntrinsicHeight(){ return dp(22); }
            public void setAlpha(int alpha){}
            public void setColorFilter(ColorFilter f){}
            public int getOpacity(){return PixelFormat.TRANSLUCENT;}
            public void draw(Canvas c){
                Paint p=new Paint(Paint.ANTI_ALIAS_FLAG);
                p.setColor(Color.parseColor(color));
                p.setStrokeWidth(1.85f);
                p.setStyle(Paint.Style.STROKE);
                p.setStrokeCap(Paint.Cap.ROUND);
                p.setStrokeJoin(Paint.Join.ROUND);
                Path path=new Path();
                c.save();
                Rect bounds=getBounds();
                c.translate(bounds.left,bounds.top);
                c.scale(bounds.width()/24f,bounds.height()/24f);
                switch(kind){
                    case "mic":
                        c.drawRoundRect(8.5f,2,15.5f,14,4,4,p);
                        c.drawArc(5,4,19,18,0,180,false,p);
                        c.drawLine(12,18,12,22,p);break;
                    case "send":
                        c.drawLine(12,5,12,20,p);
                        path.moveTo(5,11);path.lineTo(12,4);path.lineTo(19,11);break;
                    case "shield":
                        path.moveTo(12,2);path.lineTo(20,5);path.lineTo(20,11);
                        path.quadTo(20,18,12,22);path.quadTo(4,18,4,11);path.lineTo(4,5);path.close();
                        path.moveTo(9,12);path.lineTo(11,14);path.lineTo(15,10);break;
                    case "more":
                        path.moveTo(7,10);path.lineTo(12,15);path.lineTo(17,10);break;
                    case "less":
                        path.moveTo(7,14);path.lineTo(12,9);path.lineTo(17,14);break;
                    case "back":
                        path.moveTo(15,5);path.lineTo(8,12);path.lineTo(15,19);break;
                    case "stop":
                        p.setStyle(Paint.Style.FILL);c.drawRoundRect(5,5,19,19,3,3,p);break;
                    case "wave":
                        p.setStrokeWidth(2.7f);
                        float[] h={3,7,10,5.5f,2.5f};
                        for(int i=0;i<h.length;i++) c.drawLine(2+5*i,12-h[i],2+5*i,12+h[i],p);
                        break;
                }
                c.drawPath(path,p);
                c.restore();
            }
        };
    }
}
