allprojects {
    repositories {
        google()
        mavenCentral()
    }
}

val newBuildDir: Directory =
    rootProject.layout.buildDirectory
        .dir("../../build")
        .get()
rootProject.layout.buildDirectory.value(newBuildDir)

subprojects {
    val newSubprojectBuildDir: Directory = newBuildDir.dir(project.name)
    project.layout.buildDirectory.value(newSubprojectBuildDir)
}
subprojects {
    project.evaluationDependsOn(":app")

    if (name == "file_picker") {
        val filePickerProject = project
        filePickerProject.afterEvaluate {
            // file_picker 8.x pins API 34, but its Android lifecycle dependency requires API 36.
            val androidExtension = filePickerProject.extensions.findByName("android")
                ?: error("file_picker Android extension was not configured")
            val compileSdkSetter = androidExtension.javaClass.methods.firstOrNull {
                it.name == "setCompileSdk" && it.parameterCount == 1
            } ?: error("Could not set file_picker compileSdk")
            compileSdkSetter.invoke(androidExtension, 36)
        }
    }
}

tasks.register<Delete>("clean") {
    delete(rootProject.layout.buildDirectory)
}
