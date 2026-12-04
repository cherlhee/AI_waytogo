
GitHub rejected your push because some MEGACOM training dataset files exceed the **100 MB file size limit**.

You can push your Python source code without uploading the large CSV and Excel dataset files, while keeping those files on your local computer.

Simply adding files to `.gitignore` is not enough because the large files are already included in your local commit history.

## Step 1. Check your current Git status

Run the following commands in PowerShell:

```
git status
git fetch origin
git log --oneline origin/main..HEAD
```

## Step 2. Reset the unpushed commits

```
git reset --soft origin/main
```

This command:

- Removes the unpushed commits from your current branch history.
- Preserves your modified source code.
- Preserves your local dataset files.
- Does not modify the GitHub repository.

## Step 3. Modify `.gitignore`

Open the file:

```
notepad .gitignore
```

Add the following lines:

```
# MEGACOM training datasets
RESEARCH/MEGACOM/UI/training-UI/dataset/
RESEARCH/MEGACOM/UI/traing-f1-ui/dataset/

# Python cache
__pycache__/
*.pyc
```

Save and close Notepad.

If you want to exclude every `dataset` directory throughout your repository, you can instead use:

```
**/dataset/
```

## Step 4. Remove dataset files from Git tracking

```
git rm -r --cached --ignore-unmatch "RESEARCH/MEGACOM/UI/training-UI/dataset"
```

```
git rm -r --cached --ignore-unmatch "RESEARCH/MEGACOM/UI/traing-f1-ui/dataset"
```

**The `--cached` option removes files from Git tracking without deleting the actual files from your computer.**

## Step 5. Create a new commit

```
git add .
git status
```

Check that the large dataset files are not being added.

```
git commit -m "Update MEGACOM AI source code excluding datasets"
```

## Step 6. Push to GitHub

```
git push origin main
```

## Expected result

|File type|Local computer|GitHub|
|---|---|---|
|Python source code (.py)|Retained|Uploaded|
|UI source files|Retained|Uploaded|
|Configuration files|Retained|Uploaded|
|Training CSV datasets|Retained|Excluded|
|Training Excel datasets|Retained|Excluded|
|`.gitignore`|Retained|Uploaded|

For your MEGACOM project, I recommend excluding the entire `dataset` directory rather than excluding individual large files every time you collect new training data.

**Note:** This procedure assumes that the rejected commits are local, unpushed commits and that `origin/main` is your intended base branch. It consolidates those commits into one new commit. You do not need `git push --force`.