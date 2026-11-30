

const root = new URL("../", document.currentScript.src).href;

document.getElementById("navbar").innerHTML = `

<nav>

    <div class="logo">JCRADAR</div>

    <a href="${root}index.html">Home</a>

    <a href="${root}company.html">Company</a>

    <div class="dropdown">

        <a href="#technology">Technology ▾</a>

        <div class="dropdown-content">

            <a href="${root}technology/ai.html">AI</a>

            <a href="${root}technology/slam.html">SLAM</a>

            <a href="${root}technology/radar.html">RADAR/LiDAR</a>

            <a href="${root}technology/robot.html">Physical-AI</a>

        </div>

    </div>

    <a href="${root}products.html">Products</a>

    <a href="${root}research.html">R&D</a>

    <a href="${root}contact.html">Contact</a>

</nav>

`;