-- Keeps FRIDAY running; restarts it 10 s after any crash.
repeat
	try
		do shell script "/bin/bash $HOME/mini-jarvis/run.sh >> $HOME/mini-jarvis/logs/jarvis_stdout.log 2>&1"
	end try
	delay 10
end repeat
