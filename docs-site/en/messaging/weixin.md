# Connect Weixin / WeChat {#weixin}

Scan with your own Weixin account and open a direct chat with ClawBot. Scanning links your account. You do not need an app ID or a separate pairing message.

[![Weixin setup with the receiving Super Agent selected before scanning](/images/im-weixin-en.png)](/images/im-weixin-en.png)

## Link your account {#connect}

1. [Prepare a Super Agent](./overview#agent). Open **Settings → IMBot**, enable the service and select **Weixin**.
2. Check the receiving agent and its working directory. Click **Connect Weixin**.
3. Scan the QR code with your own account and confirm on your phone. If the phone shows a verification code, enter the digits in the designated Umeko field. Keep the code out of chat.
4. Wait for **Online**. Open ClawBot from the account you used to scan and send “Please reply OK.” Check for `IM_weixin` on the desktop and [verify the reply](./overview#test).

## No response after scanning {#troubleshoot}

Scan again if the QR code expires. If your login has expired, reconnect and use the same account to message the bot. Keep the computer awake and check that another client is not consuming the same bot’s messages. If a message already reached the desktop, check for pending tasks or user input.
