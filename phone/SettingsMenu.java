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
    private final java.util.Map<String,Switch> modes=new java.util.LinkedHashMap<>();
    boolean extra;
    private TextView modeHint;
    private boolean syncing;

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
        addRow(symbol,title,detail,action,null);
    }

    void modeRow(String key,String symbol,String title,String detail,boolean live) {
        Switch toggle=new Switch(page);
        toggle.setContentDescription(title);
        toggle.setShowText(false);
        toggle.setSwitchMinWidth(dp(49));
        toggle.setMinHeight(dp(48));
        GradientDrawable track=page.surface("#494A59",16);
        track.setSize(dp(49),dp(28));
        toggle.setTrackDrawable(track);
        GradientDrawable thumb=page.surface("#FFFFFF",14);
        thumb.setSize(dp(22),dp(22));
        toggle.setThumbDrawable(new InsetDrawable(thumb,dp(3)));
        int[][] states={{android.R.attr.state_checked},{}};
        toggle.setTrackTintList(new ColorStateList(states,new int[]{0xff9379f0,0xff484a5a}));
        toggle.setThumbTintList(new ColorStateList(states,new int[]{0xfff7f3ff,0xffc1c1cd}));
        toggle.setEnabled(!live);
        toggle.setOnCheckedChangeListener((button,on)->{
            if(syncing)return;
            page.chooseMode(on?key:"");
        });
        modes.put(key,toggle);
        addRow(symbol,title,detail,()->toggle.performClick(),toggle);
    }

    void showMode(String selected,boolean live) {
        if(!extra)return;
        if(modeHint==null) modeHint=page.label(list,"",13);
        String hint=live?(selected.isEmpty()?"完整聆听中 · 停止后可切换":"停止聆听后可切换"):
            selected.isEmpty()?"不选即为完整聆听":"仅下次生效，停止后恢复完整聆听";
        if(!hint.contentEquals(modeHint.getText())) {
            modeHint.setText(hint);
            modeHint.setPadding(dp(12),dp(9),dp(8),0);
        }
        syncing=true;
        for(java.util.Map.Entry<String,Switch> item:modes.entrySet())
            item.getValue().setChecked(item.getKey().equals(selected));
        syncing=false;
    }

    private void addRow(String symbol,String title,String detail,Runnable action,Switch toggle) {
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
        if(toggle!=null) {
            row.addView(toggle,-2,-2);
            row.setEnabled(toggle.isEnabled());
            row.setFocusable(false);
        } else if(!destructive && !"link".equals(symbol) && !"pause".equals(symbol) && !"stop".equals(symbol)) {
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
        modes.clear();
        modeHint=null;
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
