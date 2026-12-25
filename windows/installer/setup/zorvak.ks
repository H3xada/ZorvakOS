# The answers given in Windows. ZorvakOS Setup fills in the words between @ signs.
%pre --interpreter=/bin/bash --log=/tmp/zorvak-before.log
bash /run/install/repo/zorvak/before.sh
%end

%onerror --interpreter=/bin/bash --log=/tmp/zorvak-failed.log
bash /run/install/repo/zorvak/failed.sh
%end

%include @OWN@
%include /tmp/zorvak-disk.ks
graphical
lang @LANGUAGE@
keyboard --xlayouts=@KEYBOARD@
timezone @TIMEZONE@ --utc
rootpw --lock
user --name=@NAME@ --groups=wheel --iscrypted --password=@PASSWORD@
reboot

%post --nochroot --erroronfail --interpreter=/bin/bash
bash /run/install/repo/zorvak/first-start.sh install
%end
