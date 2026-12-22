package top.xinmatrix.secretarylab;

import android.app.Activity;
import android.graphics.*;
import android.graphics.drawable.GradientDrawable;
import android.os.Bundle;
import android.view.*;
import android.widget.*;

abstract class LocalPage extends Activity {
    LinearLayout column;
    ScrollView scroll;

    @Override protected void onCreate(Bundle state) {
        super.onCreate(state);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_SECURE);
        scroll = new ScrollView(this);
        scroll.setFitsSystemWindows(true);
        scroll.setBackgroundColor(Color.parseColor("#EFF3F0"));
        column = new LinearLayout(this);
        column.setOrientation(LinearLayout.VERTICAL);
        column.setPadding(dp(18), dp(28), dp(18), dp(52));
        scroll.addView(column);
        setContentView(scroll);
        button(column, "‹  返回", v -> finish());
    }

    int dp(int n) { return Math.round(n * getResources().getDisplayMetrics().density); }

    LinearLayout card(String title, String hint) {
        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setPadding(dp(16), dp(10), dp(16), dp(14));
        GradientDrawable bg = new GradientDrawable();
        bg.setColor(Color.WHITE);
        bg.setCornerRadius(dp(16));
        box.setBackground(bg);
        LinearLayout.LayoutParams p = new LinearLayout.LayoutParams(-1, -2);
        p.topMargin = dp(14);
        column.addView(box, p);
        label(box, title, 19);
        label(box, hint, 14);
        return box;
    }

    TextView label(LinearLayout parent, String text, int size) {
        TextView view = new TextView(this);
        view.setText(text);
        view.setTextSize(size);
        view.setPadding(0, dp(6), 0, dp(6));
        view.setLineSpacing(dp(2), 1);
        view.setTextColor(Color.parseColor("#15382F"));
        if (size >= 18) view.setTypeface(Typeface.DEFAULT_BOLD);
        parent.addView(view, -1, -2);
        return view;
    }

    Button button(LinearLayout parent, String title, View.OnClickListener action) {
        Button b = new Button(this);
        b.setText(title);
        b.setTextColor(Color.parseColor("#12523F"));
        b.setOnClickListener(action);
        parent.addView(b, -1, -2);
        return b;
    }
}
