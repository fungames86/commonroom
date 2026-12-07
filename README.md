# Commonroom

Source: https://github.com/fungames86/commonroom

A hangout on this Mac. You can message, start a voice or video call, and open a game from the same window.

It is for your Wi-Fi. It does not connect to a public chat site.

## Install

Double-click `Install Commonroom.command`, or:

```bash
zsh scripts/install.sh
open ~/Applications/Commonroom.app
```

The first time, the Mac may ask if **python3** can accept incoming connections. That helper is Commonroom. Choose Allow so someone on your Wi-Fi can join.

## Come in

Type your name and choose **Come in**. Then choose **Invite** and copy the link.

That link is the only way in. Someone else on the same Wi-Fi opens it and accepts the certificate warning once. Opening the plain address, without the link, stays locked.

In Safari the warning looks like this: Show Details, then visit this website.

## What you can do

- **Rooms** are for messages. General, games, and ideas are already there. New room adds another.
- **Hangout** is the voice and video room. Join with voice, or join with video. Mute, Camera, and Leave are on the call bar. Headphones keep the call clear.
- **Call** or **Video** on a person rings only that person.
- **Games** lists the apps in your Applications folder. **Open** starts one on this Mac. **Invite** posts it in the games room.
- A friend on another device can tap **Ask**. You get a question, and the game opens only if you tap Open.

Messages are saved on this Mac in `~/Library/Application Support/Commonroom`. Calls go from one computer to the other on the Wi-Fi. They are not uploaded anywhere.

## Try a call on this Mac

Open Commonroom, copy the invite link, then open that link in Safari and pick a second name. Call that name from the People list. Allow the microphone when the Mac asks.
