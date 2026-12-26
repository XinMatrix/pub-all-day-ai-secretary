package top.xinmatrix.secretarylab;

import android.app.Dialog;
import android.content.res.ColorStateList;
import android.graphics.Color;
import android.graphics.drawable.*;
import android.view.*;
import android.widget.*;

/** A scrollable settings page that leaves the voice session and pending draft intact. */
final class SettingsMenu {
    private final Main page;
    private final Dialog dialog;
    private final LinearLayout list;
    private LinearLayout group;
    private final TextView state;
    private String rowsKey;

    SettingsMenu(Main page) {
        this.page=page;
        dialog=new Dialog(page,android.R.style.Theme_Material_NoActionBar);
        dialog.setOnDismissListener(d->page.settingsClosed(this));
        Window w=dialog.getWindow();
        w.addFlags(WindowManager.LayoutParams.FLAG_SECURE);
        w.setStatusBarColor(Color.parseColor(LocalPage.BG));
        w.setNavigationBarColor(Color.parseColor(LocalPage.BG));
        LinearLayout root=new LinearLayout(page);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setFitsSystemWindows(true);
        root.setBackgroundColor(Color.parseColor(LocalPage.BG));
        LinearLayout header=new LinearLayout(page);
        header.setGravity(Gravity.CENTER_VERTICAL);
        header.setPadding(dp(6),dp(6),dp(18),dp(6));
        root.addView(header,-1,-2);
        ImageButton back=new ImageButton(page);
        back.setContentDescription("返回");
        back.setImageDrawable(page.icon("back",LocalPage.INK));
        back.setBackground(ripple());
        back.setOnClickListener(v->dialog.dismiss());
        header.addView(back,dp(48),dp(48));
        TextView title=page.label(header,"设置",21);
        title.setLayoutParams(new LinearLayout.LayoutParams(0,-2,1));
        state=page.label(header,"",13);
        state.setLayoutParams(new LinearLayout.LayoutParams(-2,-2));
        ScrollView scroll=new ScrollView(page);
        scroll.setVerticalScrollBarEnabled(false);
        root.addView(scroll,new LinearLayout.LayoutParams(-1,0,1));
        list=new LinearLayout(page);
        list.setOrientation(LinearLayout.VERTICAL);
        list.setPadding(dp(18),0,dp(18),dp(28));
        scroll.addView(list,-1,-2);
        dialog.setContentView(root);
    }

    int dp(int n) {return page.dp(n);}

    private Drawable ripple() {
        return new RippleDrawable(ColorStateList.valueOf(0x26ffffff),null,page.surface("#FFFFFF",14));
    }

    void section(String name) {
        TextView heading=page.label(list,name,13);
        heading.setPadding(dp(12),dp(16),0,dp(8));
        heading.setTextColor(Color.parseColor(LocalPage.ACCENT));
        group=new LinearLayout(page);
        group.setOrientation(LinearLayout.VERTICAL);
        group.setBackground(page.surface(LocalPage.PANEL,18));
        list.addView(group,-1,-2);
    }

    void row(String symbol,String title,String detail,Runnable action) {
        boolean destructive="trash".equals(symbol);
        String tint=destructive?"#FF9B9F":LocalPage.ACCENT;
        if(group.getChildCount()>0) {
            View line=new View(page);
            line.setBackgroundColor(0x18ffffff);
            LinearLayout.LayoutParams lp=new LinearLayout.LayoutParams(-1,1);
            lp.leftMargin=dp(57);
            group.addView(line,lp);
        }
        LinearLayout row=new LinearLayout(page);
        row.setGravity(Gravity.CENTER_VERTICAL);
        row.setMinimumHeight(dp(60));
        row.setPadding(dp(15),dp(7),dp(13),dp(7));
        row.setFocusable(true);
        row.setBackground(ripple());
        ImageView lead=new ImageView(page);
        lead.setImageDrawable(page.icon(symbol,tint));
        lead.setScaleType(ImageView.ScaleType.FIT_XY);
        row.addView(lead,dp(28),dp(28));
        LinearLayout text=new LinearLayout(page);
        text.setOrientation(LinearLayout.VERTICAL);
        text.setPadding(dp(14),0,dp(8),0);
        row.addView(text,new LinearLayout.LayoutParams(0,-2,1));
        TextView main=page.label(text,title,16);
        main.setPadding(0,0,0,0);
        if(destructive) main.setTextColor(Color.parseColor(tint));
        if(!detail.isEmpty()) {
            TextView sub=page.label(text,detail,13);
            sub.setPadding(0,dp(3),0,0);
        }
        if(!destructive && !"link".equals(symbol) && !"pause".equals(symbol) && !"stop".equals(symbol)) {
            ImageView arrow=new ImageView(page);
            arrow.setImageDrawable(page.icon("back","#838797"));
            arrow.setRotation(180);
            row.addView(arrow,dp(17),dp(17));
        }
        // Keep the opaque settings window behind child activities and prompts.
        row.setOnClickListener(v->action.run());
        group.addView(row,-1,-2);
    }

    boolean needsRows(String connection,String key) {
        if(!connection.contentEquals(state.getText())) state.setText(connection);
        if(key.equals(rowsKey)) return false;
        rowsKey=key;
        list.removeAllViews();
        return true;
    }

    boolean showing() {return dialog.isShowing();}
    void dismiss() {dialog.dismiss();}

    void show() {
        dialog.show();
        dialog.getWindow().setLayout(-1,-1);
    }
}
