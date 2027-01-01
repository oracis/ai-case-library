#!/bin/sh
# 只改 10-21/10-22 两笔同题落账的标题（按正文 appmsgid 区分），其余消息原样透传
msg=$(cat)
case "$msg" in
  *2247484558*)
    printf '%s\n' "$msg" | sed '1s/.*/chore(台账): 四平台落账 10-21（startclaw\/insect-bite-id\/autoreels-ai\/gojiberryai）/'
    ;;
  *2247484559*)
    printf '%s\n' "$msg" | sed '1s/.*/chore(台账): 四平台落账 10-22（outrank\/kibu\/magicslides-app\/chatbase）/'
    ;;
  *)
    printf '%s\n' "$msg"
    ;;
esac
