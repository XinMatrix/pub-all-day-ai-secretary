package top.xinmatrix.secretarylab;

import android.app.Activity;
import android.app.AlertDialog;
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

    // Use the platform dialog for keyboard, accessibility and back handling.
    // The app owns the header, surface, scrolling content and action colours.
    AlertDialog.Builder prompt(String symbol,String title) {
        boolean danger="trash".equals(symbol);
        String accent=danger?"#FF9B9F":ACCENT;
        LinearLayout header=new LinearLayout(this);
        header.setGravity(Gravity.CENTER_VERTICAL);
        header.setPadding(dp(22),dp(23),dp(22),dp(12));
        ImageView image=new ImageView(this);
        image.setImageDrawable(icon(symbol,accent));
        image.setScaleType(ImageView.ScaleType.FIT_XY);
        image.setPadding(dp(9),dp(9),dp(9),dp(9));
        image.setBackground(surface(danger?"#40232F":"#322C4A",16));
        header.addView(image,dp(48),dp(48));
        TextView heading=label(header,title,19);
        heading.setLayoutParams(new LinearLayout.LayoutParams(0,-2,1));
        heading.setTextColor(Color.parseColor(accent));
        heading.setPadding(dp(13),0,0,0);
        AlertDialog.Builder builder=new AlertDialog.Builder(this,android.R.style.Theme_Material_Dialog_Alert) {
            @Override public AlertDialog create() {
                AlertDialog dialog=super.create();
                Window win=dialog.getWindow();
                win.addFlags(WindowManager.LayoutParams.FLAG_SECURE);
                win.setBackgroundDrawable(new InsetDrawable(surface(PANEL,28),dp(10)));
                win.setDimAmount(.64f);
                win.getDecorView().setPadding(dp(10),dp(10),dp(10),dp(19));
                dialog.setOnShowListener(unused->{
                    int width=Math.min(dp(460),getResources().getDisplayMetrics().widthPixels-dp(18));
                    win.setLayout(width,WindowManager.LayoutParams.WRAP_CONTENT);
                    TextView body=dialog.findViewById(android.R.id.message);
                    if(body!=null) {
                        body.setTextColor(Color.parseColor("#D5D6E3"));
                        body.setTextSize(15);
                        body.setLineSpacing(dp(5),1);
                    }
                    if(dialog.getListView()!=null) {
                        dialog.getListView().setVerticalScrollBarEnabled(false);
                        dialog.getListView().setDivider(null);
                    }
                    for(int id:new int[]{AlertDialog.BUTTON_NEGATIVE,AlertDialog.BUTTON_NEUTRAL,AlertDialog.BUTTON_POSITIVE}) {
                        Button b=dialog.getButton(id);
                        if(b==null || b.getVisibility()!=View.VISIBLE)continue;
                        boolean primary=id==AlertDialog.BUTTON_POSITIVE;
                        tint(b,primary?(danger?"#492833":"#383152"):PANEL,primary?accent:id==AlertDialog.BUTTON_NEUTRAL?ACCENT:INK);
                        b.setAllCaps(false);
                        b.setMinWidth(dp(64));
                        b.setMinHeight(dp(46));
                        b.setTextSize(15);
                        b.setPadding(dp(13),0,dp(13),0);
                    }
                });
                return dialog;
            }
        };
        return builder.setCustomTitle(header);
    }

    void showPicker(AlertDialog picker) {
        Window window=picker.getWindow();
        window.addFlags(WindowManager.LayoutParams.FLAG_SECURE);
        window.setBackgroundDrawable(new InsetDrawable(surface(PANEL,24),dp(10)));
        window.setDimAmount(.64f);
        picker.show();
        for(int id:new int[]{AlertDialog.BUTTON_POSITIVE,AlertDialog.BUTTON_NEGATIVE}) {
            Button button=picker.getButton(id);
            if(button!=null) button.setTextColor(Color.parseColor(ACCENT));
        }
    }

    View inset(View content) {
        FrameLayout box=new FrameLayout(this);
        box.setPadding(dp(20),dp(4),dp(20),dp(12));
        box.addView(content,-1,-2);
        return box;
    }

    void inputStyle(EditText text) {
        text.setTextColor(Color.parseColor(INK));
        text.setHintTextColor(Color.parseColor(MUTED));
        text.setBackground(surface(BG,15));
        text.setTextSize(16);
        text.setPadding(dp(14),dp(14),dp(14),dp(14));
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
                    case "search":
                        c.drawCircle(10.5f,10.5f,7,p);
                        c.drawLine(16,16,21,21,p);break;
                    case "person":
                        c.drawCircle(12,7.5f,4,p);
                        path.moveTo(4,21);path.cubicTo(4,11,20,11,20,21);break;
                    case "pin":
                        c.drawCircle(12,10,2.6f,p);
                        path.moveTo(12,22);path.cubicTo(-11,-3,35,-3,12,22);break;
                    case "bell":
                        path.moveTo(4,17);path.lineTo(20,17);path.quadTo(18,15,18,10);
                        path.cubicTo(18,1,6,1,6,10);path.quadTo(6,15,4,17);
                        c.drawArc(10,18,14,22,0,180,false,p);break;
                    case "folder":
                        path.moveTo(3,5);path.lineTo(9,5);path.lineTo(12,8);
                        path.lineTo(21,8);path.lineTo(21,19);path.lineTo(3,19);path.close();break;
                    case "camera":
                        c.drawRoundRect(2,6,22,20,4,4,p);c.drawCircle(12,13,4,p);
                        c.drawLine(9,3,15,3,p);break;
                    case "bluetooth":
                        path.moveTo(5,6);path.lineTo(18,17);path.lineTo(12,22);
                        path.lineTo(12,2);path.lineTo(18,7);path.lineTo(5,18);break;
                    case "gear":
                        p.setStrokeWidth(1.7f);
                        for(int i=0;i<8;i++) {
                            for(int j=0;j<4;j++) {
                                double angle=Math.toRadians(i*45+new int[]{-12,-8,8,12}[j]);
                                float r=j==0 || j==3?7.5f:10f;
                                float x=12+r*(float)Math.cos(angle),y=12+r*(float)Math.sin(angle);
                                if(i==0 && j==0) path.moveTo(x,y); else path.lineTo(x,y);
                            }
                        }
                        path.close();
                        c.drawCircle(12,12,3.1f,p);break;
                    case "scan":
                        for(int i=0;i<4;i++) {
                            c.drawLine(3,3,8,3,p);c.drawLine(3,3,3,8,p);
                            c.rotate(90,12,12);
                        }
                        c.drawLine(5,12,19,12,p);break;
                    case "download":
                        path.moveTo(12,3);path.lineTo(12,15);
                        path.moveTo(7,10);path.lineTo(12,15);path.lineTo(17,10);
                        path.moveTo(4,16);path.lineTo(4,20);path.lineTo(20,20);path.lineTo(20,16);break;
                    case "calendar":
                        c.drawRoundRect(3,5,21,21,3,3,p);
                        c.drawLine(3,10,21,10,p);c.drawLine(8,3,8,7,p);c.drawLine(16,3,16,7,p);
                        c.drawLine(8,15,12,15,p);break;
                    case "retry":
                        c.drawArc(4,4,20,20,207,294,false,p);
                        path.moveTo(4,3);path.lineTo(4,9);path.lineTo(10,9);break;
                    case "link":
                        c.drawLine(9,15,15,9,p);c.rotate(-45,12,12);
                        c.drawArc(1,7,12,17,90,180,false,p);c.drawArc(12,7,23,17,-90,180,false,p);
                        for(int y:new int[]{7,17}){c.drawLine(6.5f,y,10,y,p);c.drawLine(14,y,17.5f,y,p);}
                        break;
                    case "note":
                        c.drawRoundRect(4,3,20,21,3,3,p);c.drawLine(8,9,16,9,p);
                        c.drawLine(8,14,13,14,p);break;
                    case "clock":
                        c.drawCircle(12,12,9,p);
                        path.moveTo(12,6);path.lineTo(12,12);path.lineTo(16,14);break;
                    case "record":
                        c.drawCircle(12,12,9,p);p.setStyle(Paint.Style.FILL);
                        c.drawCircle(12,12,4,p);break;
                    case "pause":
                        c.drawLine(8,5,8,19,p);c.drawLine(16,5,16,19,p);break;
                    case "trash":
                        path.moveTo(5,6);path.lineTo(6.5f,21);path.lineTo(17.5f,21);path.lineTo(19,6);
                        c.drawLine(3,6,21,6,p);c.drawLine(9,3,15,3,p);
                        c.drawLine(10,10,10,17,p);c.drawLine(14,10,14,17,p);break;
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
