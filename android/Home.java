package xyz.easydrop.receive;
import android.app.*;
import android.content.*;
import android.graphics.Color;
import android.os.*;
import android.view.*;
import android.widget.*;
import android.net.Uri;
import android.provider.Settings;
import android.text.InputType;
import java.net.*;
import org.json.JSONObject;

public class Home extends Activity {
    SharedPreferences prefs;
    LinearLayout layout;
    TextView status;
    int dp(int n){return Math.round(n*getResources().getDisplayMetrics().density);}
    TextView line(String text,int size,int color){
        TextView t=new TextView(this);t.setText(text);t.setTextSize(size);t.setTextColor(color);
        t.setPadding(0,dp(12),0,dp(8));layout.addView(t);return t;
    }
    Button button(String text,View.OnClickListener action){
        Button b=new Button(this);b.setText(text);b.setAllCaps(false);b.setTextColor(Color.WHITE);
        b.setBackgroundTintList(android.content.res.ColorStateList.valueOf(0xff2457e6));
        b.setOnClickListener(action);layout.addView(b,-1,dp(56));return b;
    }
    public void onCreate(Bundle b){
        super.onCreate(b);prefs=getSharedPreferences("drop",0);Receive.BASE=prefs.getString("base","");
        ScrollView sc=new ScrollView(this);layout=new LinearLayout(this);layout.setOrientation(1);
        layout.setPadding(dp(24),dp(40),dp(24),dp(24));sc.addView(layout);setContentView(sc);
        if(!configure(getIntent()))render();
    }
    protected void onNewIntent(Intent i){super.onNewIntent(i);setIntent(i);configure(i);}
    // 设置页「一键配置」传来的服务地址和接收密钥：直接保存并开启接收，不用输入
    boolean configure(Intent i){
        Uri u=i==null?null:i.getData();
        if(u==null||!"easydrop".equals(u.getScheme())||!"setup".equals(u.getHost()))return false;
        String base=u.getQueryParameter("base"),token=u.getQueryParameter("token"),send=u.getQueryParameter("send");
        if(base==null||token==null||!base.startsWith("https://")||token.isEmpty())return false;
        base=base.replaceAll("/+$","");
        stopService(new Intent(this,Receive.class));
        Receive.BASE=base;
        prefs.edit().putString("base",base).putString("token",token).putString("send",send==null?"":send).apply();
        enable();
        Toast.makeText(this,"已连接 "+Uri.parse(base).getHost(),Toast.LENGTH_LONG).show();
        return true;
    }
    final SharedPreferences.OnSharedPreferenceChangeListener listener=(p,k)->{
        if("status".equals(k)&&status!=null)status.setText(p.getString(k,""));
    };
    protected void onStart(){super.onStart();prefs.registerOnSharedPreferenceChangeListener(listener);
        if(enrolled()&&prefs.getBoolean("enabled",false))startForegroundService(new Intent(this,Receive.class));}
    protected void onStop(){prefs.unregisterOnSharedPreferenceChangeListener(listener);super.onStop();}
    void render(){
        layout.removeAllViews();line("EasyDrop",32,0xff162446);
        line("文字自动复制，照片和文件自动保存",18,0xff334567);
        if(!enrolled()){
            line("填写服务地址和访问密码，仅首次需要。",15,0xff64718a);
            EditText addr=new EditText(this);addr.setHint("https://drop.example.com/drop");addr.setSingleLine();
            addr.setInputType(InputType.TYPE_CLASS_TEXT|InputType.TYPE_TEXT_VARIATION_URI);
            addr.setText(prefs.getString("base",""));layout.addView(addr);
            EditText pw=new EditText(this);pw.setHint("访问密码");pw.setSingleLine();
            pw.setInputType(InputType.TYPE_CLASS_TEXT|InputType.TYPE_TEXT_VARIATION_PASSWORD);
            layout.addView(pw);
            button("开启自动接收",v->{
                String password=pw.getText().toString().trim();
                String base=addr.getText().toString().trim().replaceAll("/+$","");
                if(password.isEmpty())return;
                if(!base.startsWith("https://")){status.setText("服务地址需要以 https:// 开头");return;}
                Receive.BASE=base;
                v.setEnabled(false);status.setText("正在连接…");
                new Thread(()->{
                    try{
                        HttpURLConnection login=Receive.connect("/login",null);
                        login.setRequestMethod("POST");login.setDoOutput(true);
                        login.setRequestProperty("Content-Type","application/x-www-form-urlencoded");
                        try(java.io.OutputStream out=login.getOutputStream()){out.write(("password="+URLEncoder.encode(password,"UTF-8")).getBytes("UTF-8"));}
                        if(login.getResponseCode()!=303)throw new Exception();
                        String cookie=login.getHeaderField("Set-Cookie");
                        login.disconnect();
                        if(cookie==null){runOnUiThread(()->{status.setText("密码不正确");v.setEnabled(true);});return;}
                        HttpURLConnection enroll=Receive.connect("/api/phone/enroll",null);
                        enroll.setRequestProperty("Cookie",cookie.split(";")[0]);enroll.setRequestMethod("POST");
                        JSONObject got=new JSONObject(Receive.read(enroll));
                        prefs.edit().putString("token",got.getString("token")).putString("send",got.optString("send",""))
                            .putString("base",base).apply();
                        runOnUiThread(()->enable());
                    }catch(Exception e){runOnUiThread(()->{v.setEnabled(true);status.setText("连接失败，请检查服务地址和网络后重试。");});}
                }).start();
            });
            status=line("",15,0xffbd3737);return;
        }
        boolean enabled=prefs.getBoolean("enabled",false);
        status=line(enabled?prefs.getString("status","正在连接…"):"已暂停",17,0xff166854);
        line("保存位置 · 下载 / EasyDrop",16,0xff334567);
        button("查看下载",v->startActivity(new Intent(DownloadManager.ACTION_VIEW_DOWNLOADS)));
        line("请在系统的应用设置中允许自启动、通知和后台运行（vivo、小米、华为等系统默认会限制）。请勿强行停止应用。",15,0xff64718a);
        button("打开系统应用设置",v->startActivity(new Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS,Uri.parse("package:"+getPackageName()))));
        button(enabled?"暂停接收":"恢复接收",v->{
            if(!enabled){enable();return;}
            prefs.edit().putBoolean("enabled",false).apply();stopService(new Intent(this,Receive.class));render();
        });
        line(prefs.getString("send","").isEmpty()?"要用分享菜单发送，请在设置页重新点「一键配置」。"
            :"发送：在任意应用里点分享，选「发到电脑」或「发到 iPad」。",15,0xff64718a);
    }
    boolean enrolled(){return prefs.contains("token")&&!prefs.getString("base","").isEmpty();}
    void enable(){
        prefs.edit().putBoolean("enabled",true).putString("status","正在连接…").apply();
        startForegroundService(new Intent(this,Receive.class));render();
        if(Build.VERSION.SDK_INT>=33&&checkSelfPermission("android.permission.POST_NOTIFICATIONS")!=0)
            requestPermissions(new String[]{"android.permission.POST_NOTIFICATIONS"},1);
    }
}
