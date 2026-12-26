package fpv.racetimer;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.content.pm.ServiceInfo;
import android.os.IBinder;
import android.os.PowerManager;

/** Keeps the timer and the remote control running while the screen is off or another app is open. */
public final class TimerService extends Service {
    private static final String OFF = "off", REMOTE_OFF = "remote off";
    private PowerManager.WakeLock wake;

    @Override public int onStartCommand(Intent i, int flags, int id) {
        if (i != null && OFF.equals(i.getAction())) { Timer.get(this).receiverOff(); return START_NOT_STICKY; }
        if (i != null && REMOTE_OFF.equals(i.getAction())) { Timer.get(this).remote.stop(); return START_NOT_STICKY; }
        getSystemService(NotificationManager.class).createNotificationChannel(
                new NotificationChannel("timer", "Receiver and laptop control", NotificationManager.IMPORTANCE_LOW));
        startForeground(1, note(this), ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE);
        if (wake == null) {
            wake = getSystemService(PowerManager.class).newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "racetimer:listen");
            wake.acquire();
        }
        return START_NOT_STICKY;
    }

    /** Brings the notification up to date while the service runs. */
    static void refresh(Context c) { c.getSystemService(NotificationManager.class).notify(1, note(c)); }

    private static Notification note(Context c) {
        Timer t = Timer.get(c); boolean radio = t.receiving(), remote = t.remote.on();
        Notification.Builder b = new Notification.Builder(c, "timer").setSmallIcon(R.drawable.ic_gate).setOngoing(true)
                .setContentTitle(radio ? "Race timer is listening" : "Race timer is ready for a laptop")
                .setContentIntent(PendingIntent.getActivity(c, 0, new Intent(c, MainActivity.class), PendingIntent.FLAG_IMMUTABLE));
        if (radio && remote) b.setContentText("Laptop control is on");
        if (radio) b.addAction(action(c, 1, OFF, "Turn receiver off"));
        if (remote) b.addAction(action(c, 2, REMOTE_OFF, "Turn laptop control off"));
        return b.build();
    }

    private static Notification.Action action(Context c, int code, String what, String label) {
        return new Notification.Action.Builder(null, label,
                PendingIntent.getService(c, code, new Intent(c, TimerService.class).setAction(what), PendingIntent.FLAG_IMMUTABLE)).build();
    }

    @Override public void onDestroy() { if (wake != null) { wake.release(); wake = null; } }

    @Override public IBinder onBind(Intent i) { return null; }
}
